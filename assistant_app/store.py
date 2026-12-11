"""Durable tasks; every approval is a compare-and-swap against a draft version."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, event_key TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL, target TEXT NOT NULL, sender TEXT NOT NULL,
                text TEXT NOT NULL, source TEXT NOT NULL, profile TEXT NOT NULL,
                status TEXT NOT NULL, project_id TEXT NOT NULL DEFAULT '',
                draft TEXT NOT NULL DEFAULT '', analysis TEXT NOT NULL DEFAULT '{}',
                snapshot TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1, send_uuid TEXT NOT NULL,
                receipt TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL)''')

            if 'action' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute("ALTER TABLE tasks ADD COLUMN action TEXT NOT NULL DEFAULT '{}'")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def unpack(row):
        if row is None:
            raise KeyError('任务不存在')
        item = dict(row)
        for key in ('analysis', 'snapshot', 'action'):
            item[key] = json.loads(item[key])
        return item

    def ingest(self, msg):
        now = time.time()
        key = msg.get('profile', '') + ':' + msg['key']
        with self.db() as db:
            db.execute('''INSERT OR IGNORE INTO tasks
                (id,event_key,kind,target,sender,text,source,profile,status,send_uuid,created,updated)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                (str(uuid.uuid4()), key, msg['kind'], msg['target'], msg['sender'],
                 msg['text'], msg['source'], msg.get('profile', ''), 'queued',
                 str(uuid.uuid4()), now, now))
            return self.unpack(db.execute('SELECT * FROM tasks WHERE event_key=?', (key,)).fetchone())

    def get(self, task_id):
        with self.db() as db:
            return self.unpack(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())

    def list(self, limit=200):
        with self.db() as db:
            return [self.unpack(r) for r in db.execute('''SELECT * FROM tasks
                WHERE status NOT IN ('sent','dismissed','resolved') OR id IN (
                    SELECT id FROM tasks WHERE status IN ('sent','dismissed','resolved') ORDER BY created DESC LIMIT ?)
                ORDER BY created DESC''', (limit,))]

    def latest_live_conversations(self):
        # Select before filtering status, so completing the newest message never
        # exposes an older pending reminder. Do not use list()'s history limit.
        with self.db() as db:
            return [self.unpack(r) for r in db.execute('''SELECT * FROM tasks WHERE id IN (
                SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (
                        PARTITION BY profile, kind, target ORDER BY created DESC, rowid DESC
                    ) AS position FROM tasks WHERE source='live'
                ) WHERE position=1
            ) ORDER BY created DESC, rowid DESC''')]

    def next_auto_action(self):
        with self.db() as db:
            row=db.execute("SELECT * FROM tasks WHERE status='action_ready' AND source='live' AND json_extract(snapshot,'$.rule_decision.auto_pending')=1 ORDER BY created LIMIT 1").fetchone()
            return self.unpack(row) if row else None

    def reply_work_pending(self):
        with self.db() as db:
            return db.execute("SELECT 1 FROM tasks WHERE status IN ('queued','analyzing') LIMIT 1").fetchone() is not None

    def next_queued(self):
        with self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            return self.unpack(row) if row else None

    def context(self, task):
        with self.db() as db:
            rows = db.execute('''SELECT sender,text FROM tasks WHERE kind=? AND target=? AND profile=?
                AND created<? ORDER BY created DESC LIMIT 4''',
                (task['kind'], task['target'], task['profile'], task['created'])).fetchall()
            return [dict(r) for r in reversed(rows)]

    def update(self, task_id, expected_statuses, changes, version=None):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self.unpack(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())
            if task['status'] not in expected_statuses or (version is not None and task['version'] != version):
                raise Conflict('任务或草稿已变化，请刷新后重新审核')
            changes = dict(changes, version=task['version']+1, updated=time.time())
            allowed = {'status', 'project_id', 'draft', 'analysis', 'snapshot', 'action', 'error', 'receipt', 'version', 'updated'}
            if not changes.keys() <= allowed:
                raise ValueError('非法任务字段')
            db.execute('UPDATE tasks SET '+','.join(f'{k}=?' for k in changes)+' WHERE id=?',
                       (*changes.values(), task_id))
            return self.unpack(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())

    def start_analysis(self, task_id, project_id):
        return self.update(task_id, {'queued'}, {'status': 'analyzing', 'project_id': project_id, 'error': ''})

    def finish_analysis(self, task_id, analysis, snapshot):
        reply = analysis.get('reply', '').strip()
        no_reply=analysis.get('needs_reply') is False
        todo=isinstance(analysis.get('action_plan'),dict)
        if not reply and not no_reply and not todo:
            raise ValueError('模型未生成回复草稿')
        return self.update(task_id, {'analyzing'}, {
            'status': 'action_ready' if todo else 'resolved' if no_reply else 'review', 'draft': '' if no_reply else reply, 'analysis': json.dumps(analysis, ensure_ascii=False),
            'snapshot': json.dumps(snapshot, ensure_ascii=False), 'error': ''})

    def needs_project(self, task_id):
        return self.update(task_id, {'queued', 'analyzing'}, {'status': 'needs_project', 'error': '无法确定项目，请选择后分析'})

    def fail(self, task_id, error):
        return self.update(task_id, {'queued', 'analyzing'}, {'status': 'failed', 'error': str(error)[:1000]})

    def requeue(self, task_id, version, project_id):
        return self.update(task_id, {'review', 'failed', 'needs_project', 'queued', 'resolved', 'action_ready', 'action_failed', 'action_blocked', 'action_done'},
                           {'status': 'queued', 'project_id': project_id, 'draft': '', 'analysis': '{}', 'action': '{}', 'error': ''}, version)

    def edit_draft(self, task_id, version, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 15000:
            raise ValueError('回复不能为空且不能超过 15000 字符')
        return self.update(task_id, {'review','action_done','action_blocked'}, {'draft': text.strip()}, version)

    def dismiss(self, task_id, version):
        return self.update(task_id, {'queued', 'analyzing', 'review', 'needs_project', 'failed','action_ready','action_done','action_blocked','action_failed'},
                           {'status': 'dismissed'}, version)

    def resolve(self, task_id, version, reason):
        return self.update(task_id, {'queued', 'analyzing', 'review', 'needs_project', 'failed'},
                           {'status': 'resolved', 'error': reason}, version)

    def claim_send(self, task_id, version, confirmed):
        if confirmed is not True:
            raise Conflict('必须明确确认本条回复后才能发送')
        task = self.get(task_id)
        if task['source'] != 'live' or not task['draft'].strip():
            raise Conflict('测试消息或空草稿不能发送')
        return self.update(task_id, {'review','action_done'}, {'status': 'sending'}, version)

    def sent(self, task_id, receipt):
        return self.update(task_id, {'sending'}, {'status': 'sent', 'receipt': receipt, 'error': ''})

    def send_unknown(self, task_id):
        return self.update(task_id, {'sending'}, {'status': 'send_unknown',
                           'error': '发送结果未确认，请在钉钉核实。为避免重复，本工具不会自动重发。'})

    def start_action(self, task_id, version, project_id, analysis):
        return self.update(task_id, {'action_ready','action_failed','action_blocked'},
            {'status':'action_running','project_id':project_id,'analysis':json.dumps(analysis,ensure_ascii=False),'action':'{}','draft':'','error':''}, version)

    def finish_action(self, task_id, version, result):
        status='action_blocked' if result.get('blocked') else 'action_done'
        return self.update(task_id, {'action_running'}, {'status':status,'action':json.dumps(result,ensure_ascii=False),
            'draft':result.get('reply',''), 'error':''},version)

    def fail_action(self, task_id, version, error):
        return self.update(task_id, {'action_running'}, {'status':'action_failed','error':error[:1000]},version)

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE tasks SET snapshot=json_set(snapshot,'$.rule_decision.auto_pending',json('false'),'$.rule_decision.reason','服务重启，自动待办转人工确认'),version=version+1 WHERE status='action_ready' AND json_extract(snapshot,'$.rule_decision.auto_pending')=1")
            db.execute("UPDATE tasks SET status='action_failed',version=version+1,error='处理因服务重启中断，请手动重试；未自动继续执行' WHERE status='action_running'")
            db.execute("UPDATE tasks SET status='queued',version=version+1 WHERE status='analyzing'")
            db.execute("""UPDATE tasks SET status='send_unknown',version=version+1,
                       error='发送时服务中断，请到钉钉核实；不会自动重发' WHERE status='sending'""")
