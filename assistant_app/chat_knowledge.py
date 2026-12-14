"""Local, account-scoped knowledge excerpts. No model calls or full chat archive."""
import hashlib
import json
import os
import re
import sqlite3
import time
import threading
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

SENSITIVE = re.compile(r'(?i)(密码|验证码|password|passwd|secret|api.?key|access.?token|authorization)\s*[:：=]|-----BEGIN .*PRIVATE KEY|\b(?:sk-|ghp_)[A-Za-z0-9_-]{12,}')
SCHEDULE = re.compile(r'入会|会议号|日程[：:]|会议邀请|日历邀请|\d{1,2}[:：]\d{2}\s*[—~-]\s*\d{1,2}[:：]\d{2}')
DOMAIN = re.compile(r'(?<![a-zA-Z0-9_@-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(?![a-zA-Z0-9_-])', re.I)
MIGRATION = re.compile(r'替换为|改为|更换为|迁移到|切换到')

TOPIC = re.compile(r'域名|规则|流程|方案|配置|接口|字段|实现|原因|解决|修复|报错|故障|部署|限制|权限|逻辑|约定|决定|设计|退款|支付|订阅|数据库|缓存|模型|文档|\b(?:API|SQL|HTTP|Redis|MySQL|SDK)\b', re.I)
NON_FACT = re.compile(r'麻烦问|请问|谁知道|谁能|有没有|能不能|得看看|我看看|嗯嗯|吗(?:[，。！？?\s]|$)')
SMALLTALK = re.compile(r'吃饭|午饭|晚饭|下班|周末|哈哈|有空吗|忙吗|开会|参会|评审会议')


def extract(text):
    from .knowledge_quality import boilerplate
    if not isinstance(text, str) or not 12 <= len(text.strip()) <= 16000 or SENSITIVE.search(text):
        return ''
    if SCHEDULE.search(text) or text.startswith(('未接来电：', '最近通话：')):
        return ''
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    useful = [line for line in lines if TOPIC.search(line) and not boilerplate(line) and not SMALLTALK.search(line) and not NON_FACT.search(line)
              and not line.endswith(('?', '？')) and not re.match(r'^(请问|谁知道|谁能|有没有|能不能)', line)]
    return '\n'.join(useful)[:2000]


def terms(text):
    words = set(re.findall(r'[a-zA-Z_][a-zA-Z0-9_/-]{2,}', text.lower()))
    for run in re.findall(r'[\u4e00-\u9fff]{2,}', text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return sorted(words)[:32]


class ChatKnowledge:
    def __init__(self, path, rebuild_support=True):
        self.path = str(path)
        self._recent = OrderedDict()
        self._lock = threading.RLock()
        from .knowledge_progress import ProgressMeter
        self.progress = ProgressMeter()
        with self.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY, profile TEXT NOT NULL, target TEXT NOT NULL,
                kind TEXT NOT NULL, sender TEXT NOT NULL, timestamp TEXT NOT NULL,
                body TEXT NOT NULL, digest TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL, UNIQUE(profile,target,digest))''')
            if 'message_id' not in {r[1] for r in db.execute('PRAGMA table_info(entries)')}:
                db.execute("ALTER TABLE entries ADD COLUMN message_id TEXT NOT NULL DEFAULT ''")
            db.execute('CREATE TABLE IF NOT EXISTS jobs (profile TEXT PRIMARY KEY, data TEXT NOT NULL)')
        os.chmod(self.path, 0o600)
        from .topic_knowledge import TopicKnowledge
        self.topics = TopicKnowledge(self)
        from .knowledge_rebuild import KnowledgeRebuild
        self.rebuild = KnowledgeRebuild(self) if rebuild_support else None

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10); db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def ingest(self, message):
        with self._lock:
            result = self._ingest(message)
            self.topics.ingest(message)
            # Only a short in-memory window; filtered raw conversations are never archived.
            scope = (message.get('profile'), message.get('target'))
            recent = self._recent.setdefault(scope, {})
            recent[message.get('key')] = dict(message)
            self._recent.move_to_end(scope)
            while len(self._recent) > 100:
                self._recent.popitem(last=False)
            ordered = sorted(recent.values(), key=lambda m: self._seconds(m.get('timestamp')))
            for question, answer in zip(ordered, ordered[1:]):
                qtext, atext = question.get('text', ''), answer.get('text', '')
                gap = self._seconds(answer.get('timestamp')) - self._seconds(question.get('timestamp'))
                if (question.get('kind') == answer.get('kind') == 'private'
                    and question.get('sender_id') and answer.get('sender_id')
                    and question['sender_id'] != answer['sender_id'] and 0 < gap <= 600
                    and DOMAIN.search(qtext) and ('打不开' in qtext or '不能用' in qtext)
                    and DOMAIN.search(atext) and MIGRATION.search(atext) and extract(atext)
                    and not any(pattern.search(qtext) for pattern in (SENSITIVE, SCHEDULE, SMALLTALK))):
                    body = ('邻近私聊问答候选，非显式引用，需核对来源：\n'
                            + f"前文消息 {question['key']}：{qtext[:1000]}\n"
                            + f"后续消息 {answer['key']}：{extract(atext)}")
                    self._ingest(answer, body)
            if len(recent) > 30:
                keep = {m['key'] for m in ordered[-30:]}
                self._recent[scope] = {k:v for k,v in recent.items() if k in keep}
            if self.rebuild:
                self.rebuild.record(message.get('profile'), message.get('target'), message.get('key'))
            return result

    @staticmethod
    def _seconds(value):
        try:
            text = str(value)
            if text.isdigit():
                return int(text) / (1000 if len(text) > 10 else 1)
            return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
        except (ValueError, TypeError, OverflowError):
            return 0

    def _ingest(self, message, linked_body=None):
        profile, key = message.get('profile'), message.get('key')
        if not profile or not key or not message.get('target'):
            raise ValueError('知识来源缺少账号、会话或消息 ID')
        body = linked_body or extract(message.get('text', ''))
        if not body:
            return 'filtered'
        quote = message.get('quoted')
        if not linked_body and isinstance(quote, dict):
            text = quote.get('text')
            if (quote.get('messageId') and quote.get('conversationId') == message['target']
                and isinstance(text, str) and 0 < len(text) <= 2000
                and not any(pattern.search(text) for pattern in (SENSITIVE, SCHEDULE, SMALLTALK))):
                body = f"显式引用消息 {quote['messageId']}：{text}\n回复：{body}"
        ident = hashlib.sha256((profile+'\0'+key).encode()).hexdigest()
        digest = hashlib.sha256(body.encode()).hexdigest()
        timestamp = str(message.get('timestamp', ''))
        if timestamp.isdigit():
            try:
                seconds = int(timestamp) / (1000 if len(timestamp) > 10 else 1)
                timestamp = datetime.fromtimestamp(seconds, ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
            except (ValueError, OverflowError, OSError):
                timestamp = ''
        with self.db() as db:
            changed = db.execute('INSERT OR IGNORE INTO entries (id,profile,target,kind,sender,timestamp,body,digest,deleted,created,message_id) VALUES (?,?,?,?,?,?,?,?,0,?,?)',
                (ident, profile, message['target'], message.get('kind',''), message.get('sender','')[:200],
                 timestamp[:80], body, digest, time.time(), key)).rowcount
            if linked_body:
                db.execute('UPDATE entries SET body=?,digest=? WHERE id=? AND deleted=0', (body,digest,ident))
        return 'stored' if changed else 'duplicate'

    def search(self, profile, query='', limit=50, offset=0):
        with self.db() as db:
            return [dict(r) for r in db.execute('''SELECT * FROM entries WHERE profile=? AND deleted=0
                AND instr(lower(body),lower(?))>0 ORDER BY timestamp DESC,created DESC LIMIT ? OFFSET ?''',
                (profile,query[:200],min(100,max(1,limit)),max(0,offset)))]

    def page_sources(self, profile):
        with self.db() as db:
            return [r['body'] for r in db.execute('''SELECT body FROM entries WHERE profile=?
                    AND deleted=0 AND instr(body,'https://')>0 ORDER BY timestamp DESC LIMIT 1000''',(profile,))]

    def context(self, profile, query, complex_question=False):
        from .knowledge_retrieval import combined
        return combined(self, profile, query, complex_question=complex_question)

    def remove(self, profile, ident):
        with self._lock:
            self._remove(profile, ident)
            if self.rebuild:self.rebuild.suppress_deleted(profile)

    def _remove(self, profile, ident):
        if ident.startswith('topic:'):
            self.topics.remove(profile, ident)
            return
        with self.db() as db:
            source = db.execute('SELECT message_id FROM entries WHERE profile=? AND id=?', (profile,ident)).fetchone()
        if source:
            self.topics.remove_source(profile, source['message_id'])
        with self.db() as db:
            db.execute("UPDATE entries SET deleted=1,body='',sender='',timestamp='' WHERE profile=? AND id=?",(profile,ident))

    def stats(self, profile):
        with self.db() as db:
            count=db.execute('SELECT count(*) FROM entries WHERE profile=? AND deleted=0',(profile,)).fetchone()[0]
        return dict(count=count, bytes=Path(self.path).stat().st_size, path=self.path)

    def job(self, profile):
        with self.db() as db:
            row=db.execute('SELECT data FROM jobs WHERE profile=?',(profile,)).fetchone()
            return json.loads(row[0]) if row else dict(status='idle')

    def save_job(self, profile, value):
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?)',(profile,json.dumps(value)))
