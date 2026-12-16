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

            if 'reply_history' not in {r['name'] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute("ALTER TABLE tasks ADD COLUMN reply_history TEXT NOT NULL DEFAULT '[]'")

            db.execute("""CREATE TABLE IF NOT EXISTS task_discussion (
                task_id TEXT NOT NULL, version INTEGER NOT NULL, entries TEXT NOT NULL,
                PRIMARY KEY(task_id,version))""")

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
        for key in ('analysis', 'snapshot', 'action', 'reply_history'):
            item[key] = json.loads(item[key])
        parts = item['snapshot'].get('batch')
        if parts:
            item['text'] = '\n'.join(part['text'] for part in parts)
        return item

    def ingest(self, msg, *, inbound=None):
        now = time.time()
        key = msg.get('profile', '') + ':' + msg['key']
        with self.db() as db:
            db.execute('''INSERT OR IGNORE INTO tasks
                (id,event_key,kind,target,sender,text,source,profile,status,send_uuid,created,updated,snapshot)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (str(uuid.uuid4()), key, msg['kind'], msg['target'], msg['sender'],
                 msg['text'], msg['source'], msg.get('profile', ''), 'queued',
                 str(uuid.uuid4()), now, now, json.dumps(inbound or {})))
            return self.unpack(db.execute('SELECT * FROM tasks WHERE event_key=?', (key,)).fetchone())

    def detail(self, db, task_id):
        task = self.unpack(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())
        rows = db.execute('SELECT entries FROM task_discussion WHERE task_id=? ORDER BY version', (task_id,))
        entries = [entry for row in rows for entry in json.loads(row['entries'])]
        if entries:
            task['discussion'] = entries
        return task

    def get(self, task_id):
        with self.db() as db:
            db.execute('BEGIN')
            return self.detail(db, task_id)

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

    _AUTO = """status='action_ready' AND (source='live' OR
        (source='sample' AND json_extract(snapshot,'$.rule_decision.trial')=1))
        AND json_extract(snapshot,'$.rule_decision.auto_pending')=1"""

    @staticmethod
    def sender_key(task):
        if task['source'] != 'live':
            return ('sample', task['id'])
        sender = task['snapshot'].get('incoming_sender')
        if sender:
            return ('sender', task['profile'], sender)
        return ('legacy', task['profile'], task['target'], task['sender'])

    def next_auto_action(self, busy=(), *, approval=False):
        # Earlier analyses may still be matching rules (status queued). Never
        # let a faster later result overtake them on the ordinary reply path.
        blocked = set(busy)
        with self.db() as db:
            for row in db.execute(f"""SELECT * FROM tasks
                    WHERE status IN ('queued','analyzing') OR ({self._AUTO})
                    ORDER BY source!='live',created,rowid"""):
                task = self.unpack(row)
                key = self.sender_key(task)
                if task['status'] != 'action_ready':
                    blocked.add(key)
                    continue
                is_approval = task['source']=='live' and task['snapshot']['rule_decision'].get('op_approval') is True
                if is_approval == approval and (approval or key not in blocked):
                    return task

    def next_fast_order(self, excluded, eligible):
        with self.db() as db:
            for row in db.execute("""SELECT * FROM tasks WHERE status='queued'
                    AND source='live' AND version=1 AND text LIKE '%/cm/order/detail/%'
                    ORDER BY created,rowid"""):
                if row['id'] not in excluded:
                    task = self.unpack(row)
                    if eligible(task):
                        return task

    def reply_work_pending(self):
        with self.db() as db:
            return db.execute(f"""SELECT 1 FROM tasks WHERE status IN
                ('queued','analyzing','action_running') OR ({self._AUTO}) LIMIT 1""").fetchone() is not None

    def batch_candidates(self, first):
        from .message_batch import compatible, MAX_PARTS
        group = [first]
        with self.db() as db:
            for row in db.execute("""SELECT * FROM tasks WHERE source='live' AND profile=? AND kind=?
                    AND target=? AND rowid>(SELECT rowid FROM tasks WHERE id=?) ORDER BY rowid LIMIT ?""",
                    (first['profile'],first['kind'],first['target'],first['id'],MAX_PARTS-1)):
                item = self.unpack(row)
                if not compatible(first,group[-1],item):
                    break
                group.append(item)
        return group

    def finish_batch(self, groups):
        # Commit all boundaries together. During the model call any member may
        # have been dismissed or requeued. Never swallow that user's change.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for index, group in enumerate(groups):
                leader = group[-1]
                for task in group:
                    snap = dict(task['snapshot'])
                    snap.pop('collect',None)
                    status, reason = 'queued', ''
                    if index+1 < len(groups) and task is leader:
                        snap['next_topic'] = groups[index+1][0]['event_key'].rsplit(':',1)[-1]
                    if task is not leader:
                        status, reason = 'resolved','已并入同一问题的最后一条消息'
                        snap['merged_into'] = leader['id']
                    elif len(group)>1:
                        snap['batch'] = [dict(event_key=t['event_key'],text=t['text'],created=t['created'])
                                         for t in group]
                    changed = db.execute("""UPDATE tasks SET snapshot=?,status=?,error=?,version=version+?
                            WHERE id=? AND status='queued' AND version=1 AND json_extract(snapshot,'$.collect')=1""",
                            (json.dumps(snap,ensure_ascii=False),status,reason,int(len(group)>1),task['id']))
                    if not changed.rowcount:
                        raise Conflict('连续消息已变化')

    def next_queued(self, running=None, collecting=()):
        # Keep a bounded window per sender, without mixing different chats
        # into that window. The planner may still own a row marked queued.
        from .message_batch import QUIET, MAX_PARTS, SPAN
        running = running or {}
        skipped = set(collecting)
        active = {}
        for key, target in running.values():
            active.setdefault(key, []).append(target)
        with self.db() as db:
            for row in db.execute("""SELECT * FROM tasks WHERE status='queued'
                    ORDER BY source!='live',created,rowid"""):
                if row['id'] in running or row['id'] in skipped:
                    continue
                task = self.unpack(row)
                peers = active.get(self.sender_key(task), [])
                if len(peers) >= 3 or (peers and task['target'] not in peers):
                    continue
                if task['version']==1 and task['snapshot'].get('collect'):
                    group = self.batch_candidates(task)
                    skipped.update(t['id'] for t in group)
                    if len(group)<MAX_PARTS and time.time()<min(group[-1]['created']+QUIET,task['created']+SPAN):
                        continue
                    if len(group)>1:
                        task = dict(task,_collecting=group)
                return task

    def verified_pages(self, profile):
        with self.db() as db:
            rows=db.execute('''SELECT action FROM tasks WHERE profile=? AND action LIKE '%browser_snapshot%'
                ORDER BY created DESC LIMIT 100''',(profile,)).fetchall()
        pages=set()
        for row in rows:
            result=json.loads(row['action'])
            if any(c.get('server')=='playwright' and c.get('tool')=='browser_snapshot'
                   and c.get('success') is True for c in result.get('tool_calls',[])):
                pages.update(x.split(' · ',2)[2] for x in result.get('checks',[])
                             if x.startswith('浏览器只读核查 · ') and x.count(' · ')==2 and '未完成' not in x)
        return pages

    def context(self, task):
        with self.db() as db:
            rows = db.execute('''SELECT sender,text FROM tasks WHERE kind=? AND target=? AND profile=?
                AND created<? ORDER BY created DESC LIMIT 4''',
                (task['kind'], task['target'], task['profile'], task['created'])).fetchall()
            return [dict(r) for r in reversed(rows)]

    def update(self, task_id, expected_statuses, changes, version=None, *, followup=None):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self.unpack(db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone())
            if task['status'] not in expected_statuses or (version is not None and task['version'] != version):
                raise Conflict('任务或草稿已变化，请刷新后重新审核')
            # Archive before clearing the live result, atomically with its version check.
            entries = []
            if changes.get('action') == '{}' and task['action'] and task['status']!='action_failed':
                entries.append(dict(role='assistant', at=task['updated'], result=task['action'],
                                    draft=task['draft']))
            if followup and task['status']=='action_failed' and task['error']:
                entries.append(dict(role='failure', at=task['updated'], text=task['error'], trace=task['action'].get('trace',[])))
            if followup:
                entries.append(dict(role='user', at=time.time(), text=followup))
            if entries:
                db.execute('INSERT INTO task_discussion VALUES (?,?,?)',
                           (task_id, task['version'], json.dumps(entries, ensure_ascii=False)))
            changes = dict(changes, version=task['version']+1, updated=time.time())
            allowed = {'status', 'project_id', 'draft', 'analysis', 'snapshot', 'action', 'error', 'receipt', 'reply_history', 'send_uuid', 'version', 'updated'}
            if not changes.keys() <= allowed:
                raise ValueError('非法任务字段')
            db.execute('UPDATE tasks SET '+','.join(f'{k}=?' for k in changes)+' WHERE id=?',
                       (*changes.values(), task_id))
            return self.detail(db, task_id)

    def start_analysis(self, task_id, project_id, *, rule_timing=None):
        changes={'status':'analyzing','project_id':project_id,'error':''}
        if rule_timing is not None:
            task=self.get(task_id)
            changes['snapshot']=json.dumps(dict(task['snapshot'],rule_timing=rule_timing),ensure_ascii=False)
            return self.update(task_id,{'queued'},changes,task['version'])
        return self.update(task_id,{'queued'},changes)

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
        if self.get(task_id)['snapshot'].get('merged_into'):
            raise Conflict('该消息已合并，请从合并后的问题重新分析')
        return self.update(task_id, {'review', 'failed', 'needs_project', 'queued', 'resolved', 'action_ready', 'action_failed', 'action_blocked', 'action_replied', 'action_done'},
                           {'status': 'queued', 'project_id': project_id, 'draft': '', 'analysis': '{}', 'action': '{}', 'error': ''}, version)

    def edit_draft(self, task_id, version, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 15000:
            raise ValueError('回复不能为空且不能超过 15000 字符')
        return self.update(task_id, {'review','action_done','action_blocked'}, {'draft': text.strip()}, version)

    def dismiss(self, task_id, version):
        return self.update(task_id, {'queued', 'analyzing', 'review', 'needs_project', 'failed','action_ready','action_done','action_blocked','action_replied','action_failed'},
                           {'status': 'dismissed'}, version)

    def resolve(self, task_id, version, reason):
        return self.update(task_id, {'queued', 'analyzing', 'review', 'needs_project', 'failed'},
                           {'status': 'resolved', 'error': reason}, version)

    def previous_live(self, task):
        with self.db() as db:
            row=db.execute("""SELECT * FROM tasks WHERE source='live' AND profile=? AND kind=?
                AND target=? AND json_extract(snapshot,'$.merged_into') IS NULL
                AND rowid < (SELECT rowid FROM tasks WHERE id=?)
                ORDER BY rowid DESC LIMIT 1""",
                (task['profile'],task['kind'],task['target'],task['id'])).fetchone()
            return self.unpack(row) if row else None

    def claim_automatic_reply(self, task, audit):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            latest=db.execute("""SELECT id FROM tasks WHERE source='live' AND profile=? AND kind=?
                AND target=? ORDER BY rowid DESC LIMIT 1""",
                (task['profile'],task['kind'],task['target'])).fetchone()
            if not latest or latest['id']!=task['id']:
                raise Conflict('已有新消息，自动回复已停止')
            snapshot=dict(task['snapshot'],automatic_delivery=audit)
            changed=db.execute("""UPDATE tasks SET status='sending',version=version+1,updated=?,snapshot=?,action=?,draft=?
                WHERE id=? AND version=? AND status='action_running' AND source='live' AND receipt=''""",
                (time.time(),json.dumps(snapshot,ensure_ascii=False),json.dumps(task['action'],ensure_ascii=False),
                 task['draft'],task['id'],task['version']))
            if changed.rowcount!=1:raise Conflict('草稿或任务已变化')
            return self.detail(db,task['id'])

    def claim_send(self, task_id, version, confirmed):
        if confirmed is not True:
            raise Conflict('必须明确确认本条回复后才能发送')
        task = self.get(task_id)
        if task['source'] != 'live' or not task['draft'].strip():
            raise Conflict('测试消息或空草稿不能发送')
        return self.update(task_id, {'review','action_done','action_blocked'}, {'status': 'sending'}, version)

    def sent(self, task_id, receipt):
        task = self.get(task_id)
        changes = dict(status='sent',receipt=receipt,error='')
        audit=task['snapshot'].get('automatic_delivery',{})
        if task['action'].get('blocked') or (audit.get('send_uuid')==task['send_uuid']
                                             and audit.get('kind') in ('partial','clarification')):
            history = task['reply_history'] + [dict(text=task['draft'],at=time.time(),
                                                     receipt=receipt,send_uuid=task['send_uuid'])]
            changes.update(status='action_replied',draft='',send_uuid=str(uuid.uuid4()),
                           reply_history=json.dumps(history,ensure_ascii=False))
        return self.update(task_id, {'sending'}, changes, task['version'])

    def send_unknown(self, task_id):
        return self.update(task_id, {'sending'}, {'status': 'send_unknown',
                           'error': '发送结果未确认，请在钉钉核实。为避免重复，本工具不会自动重发。'})

    def start_action(self, task_id, version, project_id, analysis, *, followup=None):
        allowed={'action_ready','action_failed','action_blocked','action_replied'}
        if followup and followup.strip():
            allowed.add('action_done')
        return self.update(task_id, allowed,
            {'status':'action_running','project_id':project_id,'analysis':json.dumps(analysis,ensure_ascii=False),'action':'{}','draft':'','error':''}, version, followup=followup)

    def finish_action(self, task_id, version, result, *, error=''):
        status='action_blocked' if result.get('blocked') else 'action_done'
        return self.update(task_id, {'action_running'}, {'status':status,'action':json.dumps(result,ensure_ascii=False),
            'draft':result.get('reply',''), 'error':error},version)

    def fail_action(self, task_id, version, error, trace=None):
        changes={'status':'action_failed','error':error[:1000]}
        if trace:changes['action']=json.dumps(dict(trace=trace),ensure_ascii=False)
        return self.update(task_id, {'action_running'}, changes,version)

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE tasks SET snapshot=json_set(snapshot,'$.rule_decision.auto_pending',json('false'),'$.rule_decision.reason','服务重启，自动待办转人工确认'),version=version+1 WHERE status='action_ready' AND json_extract(snapshot,'$.rule_decision.auto_pending')=1")
            db.execute("UPDATE tasks SET status='action_failed',version=version+1,error='处理因服务重启中断，请手动重试；未自动继续执行' WHERE status='action_running'")
            db.execute("UPDATE tasks SET status='queued',version=version+1 WHERE status='analyzing'")
            db.execute("""UPDATE tasks SET status='send_unknown',version=version+1,
                       error='发送时服务中断，请到钉钉核实；不会自动重发' WHERE status='sending'""")
