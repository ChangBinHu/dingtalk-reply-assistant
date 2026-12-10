"""Local, account-scoped style examples; message content is never an instruction."""
import json
import hashlib
import re
import sqlite3
import time
from contextlib import contextmanager


def classify_reply(task, message, own_id, conversation_id):
    text = message.get('text')
    if (not own_id or not conversation_id or message.get('senderId') != own_id
            or message.get('conversationId') != conversation_id or not message.get('messageId')
            or not isinstance(text, str) or not 2 <= len(text.strip()) <= 2000
            or re.search(r'(?i)(密码|验证码|password|passwd|api.?key|access.?token|secret)\s*[:：=]', text)
            or message.get('messageAiSendFlag') or text.strip() == task.get('draft', '').strip()):
        return None
    quoted = message.get('quotedMessage') or {}
    original_id = task['event_key'].rsplit(':', 1)[-1]
    if quoted.get('messageId'):
        return 'learned' if quoted['messageId'] == original_id else None
    return 'pending'


class Memory:
    def __init__(self, path):
        self.path = str(path)
        with self.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS samples (
                id TEXT PRIMARY KEY, profile TEXT NOT NULL, kind TEXT NOT NULL,
                target TEXT NOT NULL, task_id TEXT NOT NULL, sender TEXT NOT NULL,
                question TEXT NOT NULL, reply TEXT NOT NULL, status TEXT NOT NULL,
                created REAL NOT NULL)''')
            db.execute('CREATE TABLE IF NOT EXISTS styles (profile TEXT PRIMARY KEY, summary TEXT NOT NULL DEFAULT \'\', fingerprint TEXT NOT NULL DEFAULT \'\', updated REAL NOT NULL DEFAULT 0, attempted REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT \'\')')
            columns={r[1] for r in db.execute('PRAGMA table_info(styles)')}
            if 'manual' not in columns:db.execute("ALTER TABLE styles ADD COLUMN manual TEXT NOT NULL DEFAULT ''")
            db.execute('CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            db.execute("INSERT OR IGNORE INTO state VALUES ('since', ?)", (str(time.time()),))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def since(self):
        with self.db() as db:
            return float(db.execute("SELECT value FROM state WHERE key='since'").fetchone()[0])

    def resume(self):
        with self.db() as db:
            db.execute("UPDATE state SET value=? WHERE key='since'", (str(time.time()),))

    def add(self, task, message, status):
        key = hashlib.sha256((task['profile']+'\0'+message['conversationId']+'\0'+message['messageId']).encode()).hexdigest()
        with self.db() as db:
            changed=db.execute('INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (key, task['profile'], task['kind'], task['target'], task['id'], task['sender'],
                        task['text'][:2000], message['text'].strip(), status, message.get('style_timestamp',time.time())))
            return changed.rowcount>0

    def list(self):
        with self.db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM samples WHERE status != 'deleted' ORDER BY created DESC LIMIT 200")]

    def confirm(self, sample_id):
        with self.db() as db:
            db.execute("UPDATE samples SET status='learned' WHERE id=? AND status='pending'", (sample_id,))

    def remove(self, sample_id):
        with self.db() as db:
            # Invalidate derived style when its source is deleted.
            db.execute("UPDATE styles SET summary=manual,fingerprint='',attempted=0,error='',updated=? WHERE profile IN (SELECT profile FROM samples WHERE id=?)", (time.time(),sample_id))
            # Keep only a tombstone hash so polling never resurrects deleted text.
            db.execute("UPDATE samples SET status='deleted',question='',reply='',sender='',target='',task_id='' WHERE id=?", (sample_id,))

    def clear(self):
        with self.db() as db:
            db.execute('DELETE FROM samples')
            db.execute('DELETE FROM styles')
            db.execute("DELETE FROM state WHERE key LIKE 'style-history:%'")
            db.execute("UPDATE state SET value=? WHERE key='since'", (str(time.time()),))

    def context(self, task):
        with self.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM samples WHERE status='learned' AND profile=? AND kind=? ORDER BY created DESC LIMIT 40",
                                                (task['profile'], task['kind']))]
        words = set(task['text'])
        rows.sort(key=lambda r: (r['target'] == task['target'], len(words & set(r['question']))), reverse=True)
        replies = [r['reply'] for r in rows]
        style = self.style_view(task['profile'])['summary']
        if replies and not style:
            style = f'已有 {len(replies)} 条确认样本；平均长度约 {round(sum(map(len,replies))/len(replies))} 字。仅作措辞参考，不代表固定规则。'
        return {'summary': style, 'examples': [{'question': r['question'][:300], 'reply': r['reply'][:600]} for r in rows[:4]]}

    def style_view(self, profile):
        with self.db() as db:
            row=db.execute('SELECT * FROM styles WHERE profile=?',(profile,)).fetchone()
        return dict(row) if row else dict(summary='',fingerprint='',updated=0,attempted=0,error='',manual='')

    def style_input(self, profile):
        with self.db() as db:
            rows=[dict(r) for r in db.execute("SELECT id,kind,reply,created FROM samples WHERE profile=? AND status IN ('learned','historical') ORDER BY created DESC,id DESC LIMIT 100",(profile,))]
            # Include all learned IDs so additions outside the bounded sample window are detected.
            ids=[tuple(r) for r in db.execute("SELECT id,created FROM samples WHERE profile=? AND status IN ('learned','historical') ORDER BY id",(profile,))]
        fingerprint=hashlib.sha256(json.dumps(ids).encode()).hexdigest()
        return fingerprint,rows

    def save_style(self, profile, text, expected):
        if not isinstance(text,str) or len(text)>300:raise ValueError('回复风格最多300字')
        text=text.strip()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT updated FROM styles WHERE profile=?',(profile,)).fetchone()
            if (row[0] if row else 0)!=expected:raise ValueError('风格已更新，请刷新后再保存')
            db.execute('INSERT OR IGNORE INTO styles(profile) VALUES (?)',(profile,))
            db.execute("UPDATE styles SET summary=?,manual=?,updated=?,attempted=0,error='' WHERE profile=?",(text,text,time.time(),profile))
