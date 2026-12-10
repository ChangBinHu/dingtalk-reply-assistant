"""Local, account-scoped knowledge excerpts. No model calls or full chat archive."""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

SENSITIVE = re.compile(r'(?i)(密码|验证码|password|passwd|secret|api.?key|access.?token|authorization)\s*[:：=]|-----BEGIN .*PRIVATE KEY|\b(?:sk-|ghp_)[A-Za-z0-9_-]{12,}')
SCHEDULE = re.compile(r'入会|会议号|日程[：:]|会议邀请|日历邀请|\d{1,2}[:：]\d{2}\s*[—~-]\s*\d{1,2}[:：]\d{2}')
TOPIC = re.compile(r'规则|流程|方案|配置|接口|字段|实现|原因|解决|修复|报错|故障|部署|限制|权限|逻辑|约定|决定|设计|退款|支付|订阅|数据库|缓存|模型|文档|\b(?:API|SQL|HTTP|Redis|MySQL|SDK)\b', re.I)
NON_FACT = re.compile(r'麻烦问|请问|谁知道|谁能|有没有|能不能|得看看|我看看|嗯嗯|吗(?:[，。！？?\s]|$)')
SMALLTALK = re.compile(r'吃饭|午饭|晚饭|下班|周末|哈哈|有空吗|忙吗|开会|参会|评审会议')


def extract(text):
    if not isinstance(text, str) or not 12 <= len(text.strip()) <= 16000 or SENSITIVE.search(text):
        return ''
    if SCHEDULE.search(text) or text.startswith(('未接来电：', '最近通话：')):
        return ''
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    useful = [line for line in lines if TOPIC.search(line) and not SMALLTALK.search(line) and not NON_FACT.search(line)
              and not line.endswith(('?', '？')) and not re.match(r'^(请问|谁知道|谁能|有没有|能不能)', line)]
    return '\n'.join(useful)[:2000]


def terms(text):
    words = set(re.findall(r'[a-zA-Z_][a-zA-Z0-9_/-]{2,}', text.lower()))
    for run in re.findall(r'[\u4e00-\u9fff]{2,}', text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return sorted(words)[:32]


class ChatKnowledge:
    def __init__(self, path):
        self.path = str(path)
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

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10); db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def ingest(self, message):
        profile, key = message.get('profile'), message.get('key')
        if not profile or not key or not message.get('target'):
            raise ValueError('知识来源缺少账号、会话或消息 ID')
        body = extract(message.get('text', ''))
        if not body:
            return 'filtered'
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
        return 'stored' if changed else 'duplicate'

    def search(self, profile, query='', limit=50, offset=0):
        with self.db() as db:
            return [dict(r) for r in db.execute('''SELECT * FROM entries WHERE profile=? AND deleted=0
                AND instr(lower(body),lower(?))>0 ORDER BY timestamp DESC,created DESC LIMIT ? OFFSET ?''',
                (profile,query[:200],min(100,max(1,limit)),max(0,offset)))]

    def context(self, profile, query):
        keys = terms(query)
        if not keys:
            return []
        with self.db() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM entries WHERE profile=? AND deleted=0 AND ('+
                ' OR '.join('instr(lower(body),?)>0' for _ in keys)+') ORDER BY timestamp DESC,created DESC LIMIT 100', [profile]+keys)]
        rows.sort(key=lambda r:sum(k in r['body'].lower() for k in keys),reverse=True)
        return [{k:r[k] for k in ('id','message_id','target','kind','sender','timestamp','body')} for r in rows[:4]]

    def remove(self, profile, ident):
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
