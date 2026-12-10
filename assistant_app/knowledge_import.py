"""Resumable bounded-page history import. Never sends a message."""
import json
import subprocess
import threading
import time
import re
import math
from email.utils import parsedate_to_datetime
from datetime import datetime
from zoneinfo import ZoneInfo
from .dingtalk import prefix


class HistoryReadError(ValueError):
    """Only sanitized, actionable text may be persisted in a job."""
    def __init__(self, category, message, retryable, retry_after=0):
        super().__init__(message)
        self.category = category
        self.retryable = retryable
        self.retry_after = retry_after


def classify_failure(data, stderr=''):
    values, retry_after = [], 0
    def collect(value):
        nonlocal retry_after
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            normalized = key.lower().replace('-', '').replace('_', '')
            if normalized in ('error', 'headers') and isinstance(item, dict):
                collect(item)
            elif normalized in ('code', 'errorcode', 'status', 'statuscode', 'message', 'error', 'errormessage'):
                if isinstance(item, (str, int)):
                    values.append(str(item)[:2000])
            elif normalized == 'retryafter':
                try:
                    delay = float(item)
                except (TypeError, ValueError):
                    try:
                        delay = parsedate_to_datetime(str(item)).timestamp() - time.time()
                    except (ValueError, TypeError, OverflowError):
                        continue
                if math.isfinite(delay):
                    retry_after = max(retry_after, max(0, delay))
    collect(data)
    # Raw diagnostics are used only for categorization, never saved or shown.
    text = ' '.join(values + [stderr[:4000]]).lower()
    compact = re.sub(r'[^a-z0-9]', '', text)
    if re.search(r'\b429\b|rate.?limit|too many|throttl|限流|频率', text):
        return HistoryReadError('rate_limit', '钉钉请求过于频繁，等待后重试', True, retry_after)
    if re.search(r'\b401\b|unauthorized|not logged|invalid.?token|token.*expir|未登录|登录.*过期', text):
        return HistoryReadError('auth', '钉钉登录已失效，请重新登录后继续', False)
    if re.search(r'\b403\b|forbidden|permission|access.?denied|无权限|权限不足|搜索权益', text):
        return HistoryReadError('permission', '当前账号没有历史读取权限，请检查授权或搜索权益后继续', False)
    if re.search(r'\b400\b|invalid.?argument|invalid.?param|参数.*错误|日期.*无效', text) or 'invalidargument' in compact:
        return HistoryReadError('invalid_request', '历史查询参数或日期范围无效，请调整后重试', False)
    if re.search(r'\b5\d\d\b|internal.?server|service.?unavailable|服务.*不可用', text):
        return HistoryReadError('server', '钉钉历史服务暂时异常，等待后重试', True, retry_after)
    if re.search(r'timeout|timed out|connection|network|dns|eof|超时|网络', text):
        return HistoryReadError('network', '网络连接或历史查询超时，等待后重试', True)
    return HistoryReadError('unknown', '历史接口读取失败，暂未确认原因，等待后重试', True, retry_after)


def read_page(profile,start,end,cursor):
    try:
        result=subprocess.run(prefix(profile)+['chat','message','list-all','--start',start,'--end',end,
            '--cursor',cursor,'--limit','30','--format','json'],capture_output=True,text=True,timeout=30)
    except FileNotFoundError:
        raise HistoryReadError('dependency', '未找到内置 DWS，请检查安装包', False) from None
    except (subprocess.TimeoutExpired, OSError):
        raise HistoryReadError('network', '网络连接或历史查询超时，等待后重试', True) from None
    try:
        data=json.loads(result.stdout)
    except (ValueError, TypeError):
        raise classify_failure({}, getattr(result,'stderr','')) from None
    if not isinstance(data,dict):
        raise HistoryReadError('invalid_response', '历史接口返回格式无效，等待后重试', True)
    if result.returncode != 0 or data.get('success') is not True:
        raise classify_failure(data, getattr(result,'stderr',''))
    value=data.get('result',{})
    if not isinstance(value,dict):
        raise ValueError('历史结果格式无效，进度已保留')
    batches=value.get('conversationMessagesList')
    if not isinstance(batches,list) or type(value.get('hasMore')) is not bool:
        raise ValueError('历史结果缺少完整性信息，未完成导入')
    messages=[]
    skipped_no_text=0
    for batch in batches:
        if not isinstance(batch,dict) or not isinstance(batch.get('messages'),list):
            raise ValueError('历史消息列表格式无效')
        for message in batch['messages']:
            if not isinstance(message,dict):
                raise ValueError('历史消息格式无效，进度已保留')
            cid=message.get('conversationId') or batch.get('openConversationId')
            mid=message.get('messageId') or message.get('openMessageId')
            text=message.get('text')
            if not cid or not mid:
                raise ValueError('历史消息缺少来源，进度已保留')
            # DWS may return valid message identities with a null text projection.
            # Do not turn one unreadable record into a permanently blocked page.
            if text is None:
                skipped_no_text+=1
                continue
            if not isinstance(text,str):
                raise ValueError('历史消息文本格式无效，进度已保留')
            messages.append(dict(key=str(mid),target=str(cid),kind='private' if batch.get('singleChat') else 'group',
                sender=message.get('sender',''),text=text,timestamp=message.get('createTime',''),quoted=message.get('quotedMessage'),
                sender_id=message.get('senderOpenDingTalkId') or message.get('senderId',''),
                ai=bool(message.get('messageAiSendFlag')),forwarded=bool(message.get('forwardMessage') or message.get('isForward'))))
    cursor=value.get('nextCursor')
    if value['hasMore'] and (cursor is None or not str(cursor)):
        raise ValueError('历史结果缺少下一页游标，未完成导入')
    return dict(messages=messages,skipped_no_text=skipped_no_text,has_more=value['hasMore'],cursor=str(cursor) if cursor is not None else '')


class KnowledgeImport:
    def __init__(self, knowledge, reader=read_page, retry_delays=(2,5,15,30,60), page_delay=1):
        self.knowledge=knowledge;self.reader=reader;self.lock=threading.Lock()
        self.thread=None;self.cancel=threading.Event()
        self.retry_delays=retry_delays;self.page_delay=page_delay

    def start(self, profile, start='1970-01-01', resume=False):
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError('导入尚在运行或暂停中，请稍后再试')
            job=self.knowledge.job(profile)
            if not resume or 'cursor' not in job:
                try:begin=datetime.strptime(start,'%Y-%m-%d')
                except (ValueError,TypeError):raise ValueError('开始日期需要 YYYY-MM-DD')
                now=datetime.now(ZoneInfo('Asia/Shanghai'))
                if begin.date()>now.date():raise ValueError('开始日期不能晚于今天')
                job=dict(started=time.time(),start=start+' 00:00:00',end=now.strftime('%Y-%m-%d %H:%M:%S'),cursor='0',scanned=0,stored=0,filtered=0,duplicates=0,pages=0)
            job.update(status='running',error='',error_category='',retry_attempt=0,next_retry_at=0);self.knowledge.save_job(profile,job)
            self.knowledge.progress.reset(('import',profile),job.get('scanned',0))
            self.cancel=threading.Event()
            self.thread=threading.Thread(target=self.run,args=(profile,job,self.cancel),daemon=True,name='knowledge-import')
            self.thread.start()

    def pause(self):
        self.cancel.set()

    def read_with_retry(self, profile, job, cancel):
        for attempt in range(len(self.retry_delays)+1):
            if cancel.is_set():
                return None
            try:
                page=self.reader(profile,job['start'],job['end'],job['cursor'])
                job.update(error='',error_category='',retry_attempt=0,next_retry_at=0)
                self.knowledge.save_job(profile,job)
                return page
            except HistoryReadError as exc:
                job['error_category']=exc.category
                if not exc.retryable or attempt==len(self.retry_delays):
                    if exc.retryable:
                        raise HistoryReadError(exc.category, f'{exc}；已重试 {attempt} 次，进度已保留，可稍后继续', False) from None
                    raise
                delay=max(self.retry_delays[attempt],exc.retry_after)
                job.update(error=str(exc),retry_attempt=attempt+1,retry_limit=len(self.retry_delays),next_retry_at=time.time()+delay)
                self.knowledge.save_job(profile,job)
                if cancel.wait(delay):
                    return None

    def run(self,profile,job,cancel):
        try:
            seen=set()
            while not cancel.is_set():
                page=self.read_with_retry(profile,job,cancel)
                if page is None:break
                if type(page.get('has_more')) is not bool or not isinstance(page.get('messages'),list):
                    raise ValueError('历史结果不完整')
                next_cursor=page.get('cursor')
                if page['has_more'] and (not next_cursor or next_cursor==job['cursor'] or next_cursor in seen):
                    raise ValueError('历史分页无进展，已保留进度，请重试')
                counts=dict(stored=0,filtered=0,duplicates=0)
                for message in page['messages']:
                    if cancel.is_set():break
                    result=self.knowledge.ingest(dict(message,profile=profile))
                    counts['duplicates' if result=='duplicate' else result]+=1
                if cancel.is_set():break
                seen.add(job['cursor']);job['pages']+=1;job['scanned']+=len(page['messages'])+page.get('skipped_no_text',0)
                job['skipped_no_text']=job.get('skipped_no_text',0)+page.get('skipped_no_text',0)
                for key,n in counts.items():job[key]+=n
                self.knowledge.progress.record(('import',profile),job['scanned'])
                if not page['has_more']:
                    job.update(status='complete',finished=time.time());self.knowledge.save_job(profile,job);return
                job['cursor']=next_cursor;self.knowledge.save_job(profile,job)
                cancel.wait(self.page_delay)
            job.update(status='paused',error='',retry_attempt=0)
        except (ValueError,OSError,subprocess.TimeoutExpired,TypeError,KeyError) as exc:
            job.update(status='failed',error=str(exc)[:200] if isinstance(exc,ValueError) else '读取中断，进度已保留，可继续重试')
        job['next_retry_at']=0
        self.knowledge.save_job(profile,job)
