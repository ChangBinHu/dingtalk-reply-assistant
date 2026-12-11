"""Bounded history initialization. Only verified self-authored text is learned."""
from .memory import usable_style_text
import json
import re
import threading
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from .knowledge_import import read_page

ZONE=ZoneInfo('Asia/Shanghai')

def eligible(message,own,drafts):
    text=message.get('text','')
    return bool(own and message.get('sender_id')==own and message.get('key') and message.get('target')
        and usable_style_text(text)
        and not message.get('ai') and not message.get('forwarded') and text.strip() not in drafts
        and not re.search(r'(?i)(密码|验证码|password|passwd|api.?key|access.?token|secret|私钥)\s*[:：=]|-----BEGIN .*PRIVATE KEY',text)
        and not re.fullmatch(r'\s*\[[^\]]+\]\s*',text))

class StyleHistory:
    def __init__(self,memory,reader=None):
        self.memory=memory
        self.reader=reader or (lambda profile,start,end,cursor,uid:read_page(profile,start,end,cursor))
        self.guard=threading.RLock();self.cancel=threading.Event();self.thread=None

    def view(self,profile):
        with self.memory.db() as db:
            row=db.execute('SELECT value FROM state WHERE key=?',('style-history:'+profile,)).fetchone()
        job=json.loads(row[0]) if row else {}
        if job.get('status')=='running' and not (self.thread and self.thread.is_alive()):job['status']='paused'
        return job

    def save(self,profile,job):
        with self.memory.db() as db:
            db.execute('INSERT OR REPLACE INTO state VALUES (?,?)',('style-history:'+profile,json.dumps(job)))

    def clear(self):
        with self.guard:
            self.cancel.set();self.memory.clear()

    def close(self):
        with self.guard:self.cancel.set()

    def start(self,profile,uid,own,start,allowed,finished,drafts,resume=False):
        with self.guard:
            if self.thread and self.thread.is_alive():raise ValueError('历史风格初始化正在进行')
            now=datetime.now(ZONE)
            date=datetime.strptime(start or (now-timedelta(days=30)).strftime('%Y-%m-%d'),'%Y-%m-%d').replace(tzinfo=ZONE)
            if date>now:raise ValueError('开始日期不能晚于今天')
            job=self.view(profile) if resume else {}
            if not job or job.get('status') not in ('failed','paused'):
                job=dict(start=date.strftime('%Y-%m-%d %H:%M:%S'),end=now.strftime('%Y-%m-%d %H:%M:%S'),cursor='0',scanned=0,accepted=0,pages=0,seen=[],status='running')
            job.update(status='running',error='')
            self.cancel.clear();self.save(profile,job)
            self.thread=threading.Thread(target=self.run,args=(profile,uid,own,job,allowed,finished,drafts),daemon=True)
            self.thread.start()

    def run(self,profile,uid,own,job,allowed,finished,drafts):
        try:
            while job['pages']<100 and job['accepted']<100:
                if self.cancel.is_set() or not allowed():return
                page=self.reader(profile,job['start'],job['end'],job['cursor'],uid)
                if page['has_more'] and (not page['cursor'] or page['cursor']==job['cursor'] or page['cursor'] in job['seen']):
                    raise ValueError('分页未前进')
                with self.guard:
                    if self.cancel.is_set() or not allowed():return
                    with self.memory.db() as db:
                        known={r[0].strip() for r in db.execute("SELECT reply FROM samples WHERE profile=? AND status IN ('learned','historical')",(profile,))}
                    for msg in page['messages']:
                        if not eligible(msg,own,drafts) or msg['text'].strip() in known:continue
                        try:stamp=datetime.strptime(msg.get('timestamp',''),'%Y-%m-%d %H:%M:%S').replace(tzinfo=ZONE).timestamp()
                        except ValueError:continue
                        task=dict(profile=profile,kind=msg['kind'],target=msg['target'],id='style-history',sender='本人',text='历史本人表达（仅用于风格，不推断问答关系）')
                        added=self.memory.add(task,dict(messageId=msg['key'],conversationId=msg['target'],text=msg['text'],style_timestamp=stamp),'historical')
                        known.add(msg['text'].strip())
                        if added:job['accepted']+=1
                        if job['accepted']>=100:break
                    job['scanned']+=len(page['messages'])+page.get('skipped_no_text',0);job['pages']+=1
                    job['seen'].append(job['cursor']);job['cursor']=page['cursor'];self.save(profile,job)
                if not page['has_more']:break
            with self.guard:
                if self.cancel.is_set() or not allowed():return
                job['status']='complete';job['limit_reached']=job['pages']>=100 or job['accepted']>=100;self.save(profile,job)
            finished()
        except (ValueError,RuntimeError,OSError):
            with self.guard:
                if not self.cancel.is_set():
                    job.update(status='failed',error='历史读取失败，进度已保留。可点击重试；请检查钉钉授权和网络。');self.save(profile,job)
