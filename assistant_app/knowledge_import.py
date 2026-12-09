"""Resumable bounded-page history import. Never sends a message."""
import json
import subprocess
import threading
from datetime import datetime
from zoneinfo import ZoneInfo
from .dingtalk import prefix


def read_page(profile,start,end,cursor):
    result=subprocess.run(prefix(profile)+['chat','message','list-all','--start',start,'--end',end,
        '--cursor',cursor,'--limit','30','--format','json'],capture_output=True,text=True,timeout=30)
    data=json.loads(result.stdout) if result.returncode==0 else {}
    if data.get('success') is not True:
        raise ValueError('历史读取失败，请检查钉钉授权、消息搜索权益和日期范围后重试')
    value=data.get('result',{}); batches=value.get('conversationMessagesList')
    if not isinstance(batches,list) or type(value.get('hasMore')) is not bool:
        raise ValueError('历史结果缺少完整性信息，未完成导入')
    messages=[]
    for batch in batches:
        if not isinstance(batch.get('messages'),list):
            raise ValueError('历史消息列表格式无效')
        for message in batch['messages']:
            cid=message.get('conversationId') or batch.get('openConversationId')
            mid=message.get('messageId') or message.get('openMessageId')
            text=message.get('text')
            if not cid or not mid or not isinstance(text,str):
                raise ValueError('历史消息缺少来源或文本投影，未完成导入')
            messages.append(dict(key=str(mid),target=str(cid),kind='private' if batch.get('singleChat') else 'group',
                sender=message.get('sender',''),text=text,timestamp=message.get('createTime','')))
    cursor=value.get('nextCursor')
    if value['hasMore'] and (cursor is None or not str(cursor)):
        raise ValueError('历史结果缺少下一页游标，未完成导入')
    return dict(messages=messages,has_more=value['hasMore'],cursor=str(cursor) if cursor is not None else '')


class KnowledgeImport:
    def __init__(self, knowledge, reader=read_page):
        self.knowledge=knowledge;self.reader=reader;self.lock=threading.Lock()
        self.thread=None;self.cancel=threading.Event()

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
                job=dict(start=start+' 00:00:00',end=now.strftime('%Y-%m-%d %H:%M:%S'),cursor='0',scanned=0,stored=0,filtered=0,duplicates=0,pages=0)
            job.update(status='running',error='');self.knowledge.save_job(profile,job)
            self.cancel=threading.Event()
            self.thread=threading.Thread(target=self.run,args=(profile,job,self.cancel),daemon=True,name='knowledge-import')
            self.thread.start()

    def pause(self):
        self.cancel.set()

    def run(self,profile,job,cancel):
        try:
            seen=set()
            while not cancel.is_set():
                page=self.reader(profile,job['start'],job['end'],job['cursor'])
                if type(page.get('has_more')) is not bool or not isinstance(page.get('messages'),list):
                    raise ValueError('历史结果不完整')
                next_cursor=page.get('cursor')
                if page['has_more'] and (not next_cursor or next_cursor==job['cursor'] or next_cursor in seen or not page['messages']):
                    raise ValueError('历史分页无进展，已保留进度，请重试')
                counts=dict(stored=0,filtered=0,duplicates=0)
                for message in page['messages']:
                    if cancel.is_set():break
                    result=self.knowledge.ingest(dict(message,profile=profile))
                    counts['duplicates' if result=='duplicate' else result]+=1
                if cancel.is_set():break
                seen.add(job['cursor']);job['pages']+=1;job['scanned']+=len(page['messages'])
                for key,n in counts.items():job[key]+=n
                if not page['has_more']:
                    job['status']='complete';self.knowledge.save_job(profile,job);return
                job['cursor']=next_cursor;self.knowledge.save_job(profile,job)
                cancel.wait(.2)
            job['status']='paused'
        except (ValueError,OSError,subprocess.TimeoutExpired,TypeError,KeyError) as exc:
            job.update(status='failed',error=str(exc)[:200] if isinstance(exc,ValueError) else '读取中断，进度已保留，可继续重试')
        self.knowledge.save_job(profile,job)
