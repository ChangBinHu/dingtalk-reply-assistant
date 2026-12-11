"""Resumable account-scoped rebuild; keep serving old knowledge until commit."""
import json
from contextlib import closing
import threading
import sqlite3
import time
import uuid
from pathlib import Path

STRATEGY_VERSION = '2026-12-10.1'
ACTIVE = ('running', 'paused', 'failed')


class KnowledgeRebuild:
    def __init__(self, kb):
        self.kb = kb
        self.lock = threading.Lock()
        self.shadows = {}
        with kb.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS knowledge_versions(profile TEXT PRIMARY KEY, version TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS knowledge_rebuilds(profile TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS knowledge_rebuild_inputs(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL, profile TEXT NOT NULL,
                    target TEXT NOT NULL, mid TEXT NOT NULL, data TEXT NOT NULL,
                    UNIQUE(run,target,mid));
            ''')

    def job(self, profile):
        with self.kb.db() as db:
            r = db.execute('SELECT data FROM knowledge_rebuilds WHERE profile=?', (profile,)).fetchone()
            return json.loads(r[0]) if r else {'status': 'idle'}

    def save(self, profile, job, db=None):
        if db is None:
            with self.kb.db() as conn:
                self.save(profile, job, conn)
        else:
            db.execute('INSERT OR REPLACE INTO knowledge_rebuilds VALUES (?,?)', (profile, json.dumps(job)))

    def status(self, profile):
        with self.kb._lock:
            return self._status(profile)

    def _status(self, profile):
        job = self.job(profile)
        with self.kb.db() as db:
            r = db.execute('SELECT version FROM knowledge_versions WHERE profile=?', (profile,)).fetchone()
            total = db.execute('SELECT count(*) FROM knowledge_rebuild_inputs WHERE run=?', (job.get('run',''),)).fetchone()[0]
        detail={}
        if job.get('run') and self.path(job['run']).exists():
            # Read only: progress polling must never recreate or advance a staging database.
            with closing(sqlite3.connect('file:'+str(self.path(job['run']))+'?mode=ro',uri=True)) as stage:
                n=stage.execute("SELECT count(*),sum(state='pending') FROM topic_messages WHERE profile=? AND state!='deleted'",(profile,)).fetchone()
            detail=dict(total=n[0],pending=n[1] or 0,processed=n[0]-(n[1] or 0))
        elif job['status']=='complete':
            detail=dict(total=job.get('summary_total',0),pending=0,processed=job.get('summary_total',0))
        running=job['status']=='running' and not job.get('error') and job.get('retry_at',0)<=time.time()
        progress=self.kb.progress.view(('replay',profile,job.get('run')),job.get('processed',0),total,running=running,complete=job['status']=='complete')
        shadow=self.shadows.get(job.get('run'))
        summary=shadow.progress.view(('summary',profile),detail.get('processed',0),detail.get('total',0),running=running,complete=job['status']=='complete') if shadow else dict(done=detail.get('processed',0),total=detail.get('total',0),eta_seconds=0 if job['status']=='complete' else None)
        return dict(job, progress=progress,summary_progress=summary,summary_workers=sum(w.lock.locked() for w in shadow.topics.workers) if shadow else 0, current_version=STRATEGY_VERSION, applied_version=r[0] if r else '旧版 / 未重建',
                    needs_rebuild=not r or r[0] != STRATEGY_VERSION, total=total)

    def path(self, run):
        return Path(self.kb.path).with_name(Path(self.kb.path).name + '.rebuild-' + run)

    def shadow(self, job):
        from .chat_knowledge import ChatKnowledge
        run = job['run']
        if run not in self.shadows:
            if not self.path(run).exists() and job.get('processed',0):
                job.update(cursor=0,processed=0,phase='replay',pending=0)
                self.save(job['profile'],job)
            self.shadows[run] = ChatKnowledge(self.path(run), rebuild_support=False)
        return self.shadows[run]

    @staticmethod
    def message(profile, row):
        data = json.loads(row['data'])
        data['profile'] = profile
        data['quoted'] = dict(messageId=data.get('quoted_id',''), conversationId=row['target'], text=data.get('quoted_text',''))
        return data

    def record(self, profile, target=None, mid=None, db=None):
        if db is None:
            with self.kb.db() as conn:
                self.record(profile, target, mid, conn)
            return
        r = db.execute('SELECT data FROM knowledge_rebuilds WHERE profile=?', (profile,)).fetchone()
        if not r:
            return
        job = json.loads(r[0])
        if job['status'] not in ACTIVE:
            return
        args = [profile]
        where = ''
        if mid is not None:
            where = ' AND target=? AND mid=?'; args += [target, mid]
        for row in db.execute("SELECT * FROM topic_messages WHERE profile=? AND state!='deleted'" + where, args).fetchall():
            data = self.message(profile, row)
            if not data.get('text'):
                continue
            db.execute('INSERT OR IGNORE INTO knowledge_rebuild_inputs(run,profile,target,mid,data) VALUES (?,?,?,?,?)',
                       (job['run'],profile,row['target'],row['mid'],json.dumps(data,ensure_ascii=False)))
        args = [profile]
        where = ''
        if mid is not None:
            where = ' AND target=? AND message_id=?'; args += [target, mid]
        for row in db.execute('SELECT * FROM entries WHERE profile=? AND deleted=0' + where, args).fetchall():
            data = dict(profile=profile,target=row['target'],key=row['message_id'] or row['id'],kind=row['kind'],
                        sender=row['sender'],timestamp=row['timestamp'],text=row['body'],source='legacy')
            db.execute('INSERT OR IGNORE INTO knowledge_rebuild_inputs(run,profile,target,mid,data) VALUES (?,?,?,?,?)',
                       (job['run'],profile,row['target'],data['key'],json.dumps(data,ensure_ascii=False)))

    def start(self, profile):
        with self.kb._lock:
            old = self.job(profile)
            if old['status'] in ACTIVE and old.get('version') == STRATEGY_VERSION:
                raise ValueError('已有重建任务，请继续或重试该任务')
            if old.get('run'):
                old_shadow=self.shadows.pop(old['run'],None)
                if old_shadow:old_shadow.topics.close()
                self.path(old['run']).unlink(missing_ok=True)
            job = dict(profile=profile,status='running',phase='replay',run=uuid.uuid4().hex,version=STRATEGY_VERSION,
                       cursor=0,processed=0,started=time.time(),error='',retry_at=0)
            with self.kb.db() as db:
                db.execute('DELETE FROM knowledge_rebuild_inputs WHERE profile=?', (profile,))
                self.save(profile,job,db)
                self.record(profile,db=db)
        return self.status(profile)

    def control(self, profile, resume=False):
        with self.kb._lock:
            job = self.job(profile)
            if job['status'] not in ACTIVE:
                raise ValueError('没有可继续的重建任务')
            if job.get('version') != STRATEGY_VERSION:
                raise ValueError('任务策略已更新，请安装对应版本完成旧任务后再次重建')
            self.kb.progress.reset(('replay',profile,job['run']),job.get('processed',0))
            shadow=self.shadows.get(job['run'])
            if shadow:shadow.progress.reset(('summary',profile),shadow.topics.status(profile)['processed'])
            job.update(status='running' if resume else 'paused',error='',retry_at=0)
            self.save(profile,job)

    def allowed(self, profile, job, allowed):
        current = self.job(profile)
        return allowed() and current.get('run') == job['run'] and current['status'] == 'running'

    def deleted(self, profile, target, mid):
        with self.kb.db() as db:
            return bool(db.execute("SELECT 1 FROM topic_messages WHERE profile=? AND target=? AND mid=? AND state='deleted'",
                                   (profile,target,mid)).fetchone() or db.execute('SELECT 1 FROM entries WHERE profile=? AND target=? AND message_id=? AND deleted=1',
                                   (profile,target,mid)).fetchone())

    def step(self, profile, model, allowed=lambda: True, batch=100, model_factory=None, concurrency=4):
        if not self.lock.acquire(False):
            return False
        try:
            job = self.job(profile)
            if job['status'] != 'running' or job.get('retry_at',0)>time.time() or not allowed():
                return False
            if job['version'] != STRATEGY_VERSION:
                raise ValueError('strategy changed')
            shadow = self.shadow(job)
            self.kb.progress.record(('replay',profile,job['run']),job['processed'])
            with self.kb.db() as db:
                rows = db.execute('SELECT * FROM knowledge_rebuild_inputs WHERE run=? AND seq>? ORDER BY seq LIMIT ?',
                                  (job['run'],job['cursor'],batch)).fetchall()
            for row in rows:
                with self.kb._lock:
                    if not self.allowed(profile,job,allowed):
                        return False
                    data=json.loads(row['data'])
                    if data and not self.deleted(profile,row['target'],row['mid']):
                        shadow.ingest(data)
                    job.update(cursor=row['seq'],processed=job['processed']+1,phase='replay')
                    self.save(profile,job)
            if rows:
                self.kb.progress.record(('replay',profile,job['run']),job['processed'])
                return True
            with self.kb._lock:
                if not self.allowed(profile,job,allowed):return False
                job['phase']='summarize';self.save(profile,job)
            ok = (shadow.topics.update_parallel(profile,model_factory,concurrency=concurrency,allowed=lambda:self.allowed(profile,job,allowed)) if model_factory else shadow.topics.update(profile,model,allowed=lambda:self.allowed(profile,job,allowed)))
            if not self.allowed(profile,job,allowed):
                return False
            status = shadow.topics.status(profile)
            with self.kb._lock:
                if not self.allowed(profile,job,allowed):
                    return False
                job.update(phase='summarize',pending=status['pending'],summary_total=status['total'],topics=status['count'],error=status['error'])
                job.update(retry_at=time.time()+60 if status['error'] and not model_factory else 0)
                self.save(profile,job)
            if status['pending'] or status['error']:
                return ok
            return self.publish(profile,job,shadow,allowed)
        except (ValueError,OSError,RuntimeError,KeyError,sqlite3.Error):
            with self.kb._lock:
                current = self.job(profile)
                if current['status']=='running' and current.get('run')==job.get('run'):
                    current.update(status='failed',error='重建中断，旧知识仍可使用；请继续 / 重试')
                    self.save(profile,current)
            return False
        finally:
            self.lock.release()

    def publish(self, profile, job, shadow, allowed):
        # The old summarizer may still be returning a result from before rebuild start.
        if not self.kb.topics.lock.acquire(False):
            return False
        try:
            with self.kb._lock:
                if not self.allowed(profile,job,allowed):
                    return False
                with self.kb.db() as db:
                    if db.execute('SELECT 1 FROM knowledge_rebuild_inputs WHERE run=? AND seq>?', (job['run'],job['cursor'])).fetchone():
                        return False
                    tombstones = db.execute("SELECT target,mid FROM topic_messages WHERE profile=? AND state='deleted'",(profile,)).fetchall()
                    deleted_entries = db.execute('SELECT * FROM entries WHERE profile=? AND deleted=1',(profile,)).fetchall()
                for row in tombstones:
                    shadow.topics.remove_source(profile,row['mid'])
                for row in deleted_entries:
                    shadow.topics.remove_source(profile,row['message_id'])
                    with shadow.db() as db:
                        db.execute('DELETE FROM entries WHERE id=?',(row['id'],))
                with self.kb.db() as db:
                    db.execute('ATTACH DATABASE ? AS rebuilt', (str(shadow.path),))
                    # One transaction: readers see either the complete old or new generation.
                    for table in ('entries','topic_messages','knowledge_topics'):
                        clause = " AND deleted=0" if table != 'topic_messages' else " AND state!='deleted'"
                        db.execute('DELETE FROM '+table+' WHERE profile=?'+clause,(profile,))
                        db.execute('INSERT OR IGNORE INTO '+table+' SELECT * FROM rebuilt.'+table+' WHERE profile=?',(profile,))
                    db.execute('INSERT OR REPLACE INTO knowledge_versions VALUES (?,?)',(profile,job['version']))
                    job.update(status='complete',phase='complete',finished=time.time(),error='')
                    self.save(profile,job,db)
            with self.kb.db() as db:
                db.execute("UPDATE knowledge_rebuild_inputs SET data='{}' WHERE run=?",(job['run'],))
            self.shadows.pop(job['run'],None)
            self.path(job['run']).unlink(missing_ok=True)
            return True
        finally:
            self.kb.topics.lock.release()

    def suppress_deleted(self, profile):
        job=self.job(profile)
        if job['status'] not in ACTIVE:return
        with self.kb.db() as db:
            rows=db.execute("SELECT target,mid FROM topic_messages WHERE profile=? AND state='deleted'",(profile,)).fetchall()
            rows=list(rows)+list(db.execute("SELECT target,message_id AS mid FROM entries WHERE profile=? AND deleted=1",(profile,)))
            for row in rows:
                db.execute("UPDATE knowledge_rebuild_inputs SET data='{}' WHERE run=? AND target=? AND mid=?",(job['run'],row['target'],row['mid']))
        if self.path(job['run']).exists():
            shadow=self.shadow(job)
            for row in rows:shadow.topics.remove_source(profile,row['mid'])

    def close(self):
        for shadow in list(self.shadows.values()):shadow.topics.close()
