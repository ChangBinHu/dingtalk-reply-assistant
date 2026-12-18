from concurrent.futures import ThreadPoolExecutor
import secrets
import subprocess
import threading
import uuid
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit, parse_qs
from .memory import Memory, classify_reply
from .dingtalk import own_open_id, recent_reply_messages

from .analysis import model_budget, Analyzer, Codex, MAX_CODEX_CALLS, _CODEX_SLOTS
from . import message_batch, auto_reply, sop, business_evidence, op_approval, owner_review
from .codex_sessions import Sessions
from .action_tasks import ActionRunner
from .action_rules import candidates, preparation_decision, AUTO_MODES, trial_decision, decide as decide_rules, semantic_decide, plan_default_action, revalidate, fingerprint as rule_fingerprint
import json
from .style_summary import StyleSummary
from .style_history import StyleHistory
from .auth import DwsAuth
from .codex_auth import CodexAuth
from .runtime import configure_codex
from .account_cache import AccountCache
from .conversation_cache import ConversationCache
from .bot_filter import BotFilter
from .system_messages import system_message_category
from .chat_knowledge import ChatKnowledge
from .knowledge_import import KnowledgeImport
from .dingtalk import prefix, parse_event, PRIVATE_ALL, GROUP_ALL
from .config import Config
from .dingtalk import Listener, consume_specs, identity, send_message, conversation_link
from .store import Conflict, Store
from .reply_state import ACTIVE, is_acknowledgement, reply_resolution


MAX_ACTIONS = 4


class ActionBusy(Conflict):
    """Transient capacity conflict. Leave automatic tasks in the queue."""


class Service:
    def __init__(self, state_dir, sender=None, analyzer=None):
        self.sessions = Sessions()
        self.state_dir = state_dir
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        state_dir.chmod(0o700)
        self.config = Config(state_dir/'config.json')
        self.store = Store(state_dir/'tasks.db')
        self.sops = sop.Library(self.store)
        self.memory = Memory(state_dir/'memory.db')
        self.style_summary = StyleSummary(self.memory)
        self.style_history = StyleHistory(self.memory)
        self.memory_status = '等待启用'
        self.memory_lock = threading.Lock()
        self.memory_worker = None
        self.memory_offset = 0
        self.reply_check_lock = threading.Lock()
        self.account_cache = AccountCache(lambda profile: identity(profile))
        self.conversation_cache = ConversationCache(lambda task: conversation_link(task), state_dir/'conversation-cache.json')
        self.started = False
        self.bot_filter = BotFilter()
        self.chat_knowledge = ChatKnowledge(state_dir/'chat-knowledge.db')
        self.knowledge_import = KnowledgeImport(self.chat_knowledge)
        self.knowledge_status = '等待增量消息'
        self.topic_worker = None
        self.token = secrets.token_urlsafe(32)
        self.sender = sender or send_message
        self.analyzer = analyzer or Analyzer()
        self.rule_planner = semantic_decide
        self.rule_progress = {}
        self.action_lock = threading.Lock()
        self.analysis_jobs = {}  # task ID -> (analyzer, thread)
        self.busy_senders = set()  # ordinary action execution only
        self.analysis_senders = {}
        self.collecting = set()
        self.approval_job = None
        self.fast_analysis = None
        self.action_jobs = {}  # task ID -> (runner, thread)
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.listener_lock = threading.Lock()
        self.listeners = []
        self.identity = {}
        self.connection_error = ''
        self.worker = None
        self.manager = None
        self.listen_enabled = False
        self.retry_timer = None
        self.retry_delay = 2
        self.auth = DwsAuth(self.on_login_success)
        configure_codex(state_dir)
        self.codex_auth = CodexAuth(state_dir)

    def start(self, listen=True):
        self.listen_enabled = listen
        self.started = True
        self.codex_auth.start('check')
        self.store.recover()
        self.dismiss_system_events()
        for task in self.store.list():
            if task['source'] == 'live' and task['status'] in ACTIVE and is_acknowledgement(task['text']):
                self.store.resolve(task['id'], task['version'], '确认或结束语，无需生成回复')
                continue
        self.worker = threading.Thread(target=self.work, daemon=True, name='analysis-worker')
        self.worker.start()
        if listen:
            self.restart_listeners()
            self.memory_worker = threading.Thread(target=self.learn_replies, daemon=True, name="reply-memory")
            self.memory_worker.start()
            self.topic_worker = threading.Thread(target=self.summarize_topics, daemon=True, name="knowledge-topics")
            self.topic_worker.start()

    def on_login_success(self):
        self.conversation_cache.clear()
        self.restart_listeners()

    def restart_listeners(self):
        self.account_cache.clear()
        if not self.listen_enabled or self.stop_event.is_set():
            return
        def restart():
            with self.listener_lock:
                if self.retry_timer:
                    self.retry_timer.cancel()
                    self.retry_timer = None
                for listener in self.listeners:
                    listener.stop()
                if any((x.thread and x.thread.is_alive()) or
                       (getattr(x, 'process', None) is not None and x.process.poll() is None) for x in self.listeners):
                    self.connection_error = '旧监听器尚未退出，请检查后重启服务，避免重复订阅'
                    return
                self.listeners = []
                if self.stop_event.is_set():
                    return
                cfg = self.config.get()
                if not cfg['knowledge_enabled'] and not cfg['listen_at'] and (cfg['private_mode'] == 'off' or
                    (cfg['private_mode'] == 'contacts' and not cfg['contacts'])):
                    self.connection_error = ''
                    return
                try:
                    self.identity = identity(cfg['profile'])
                    profile = self.identity['corp_id']
                    user_id = self.identity.get('user_id')
                    if not user_id:
                        raise ValueError('无法核对本人身份，暂不接收消息')
                    own = own_open_id(profile+':'+user_id, user_id)
                    cfg['profile'] = profile+':'+user_id
                    self.connection_error = ''
                    self.retry_delay = 2
                    shared_private=cfg['knowledge_enabled'] and cfg['private_mode']=='all'
                    for name, args in consume_specs(cfg):
                        if shared_private and PRIVATE_ALL in args:
                            # Both consumers need the same event. Retain the raw body
                            # for quotes, conversation ID and the self-loop marker.
                            listener=Listener('所有人私聊（含知识库）',
                                [arg for arg in args if arg!='--flatten'],
                                lambda raw,p=cfg['profile'],me=own: self.receive_private_event(raw,p,me),
                                parser=lambda raw:raw)
                            self.listeners.append(listener)
                            listener.start()
                            continue
                        # Contact subscriptions use employee IDs, private event targets use open IDs.
                        contact=args[args.index('--user')+1] if '--user' in args else ''
                        listener = Listener(name, args, lambda msg, p=cfg['profile'], me=own, c=contact:
                                            self.receive(msg, p, me, contact=c))
                        self.listeners.append(listener)
                        listener.start()
                    if cfg['knowledge_enabled']:
                        for event,label in [(PRIVATE_ALL,'知识库 · 全部私聊'),(GROUP_ALL,'知识库 · 全部群聊')]:
                            if event==PRIVATE_ALL and shared_private:continue
                            listener=Listener(label,prefix(cfg['profile'])+['event','consume',event,'--format','ndjson'],
                                lambda msg,p=cfg['profile']: self.receive_knowledge(msg,p),
                                parser=lambda raw: parse_event(raw,knowledge=True))
                            self.listeners.append(listener);listener.start()
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    self.connection_error = str(exc)[:300]
                    if not self.stop_event.is_set():
                        self.retry_timer = threading.Timer(self.retry_delay, self.restart_listeners)
                        self.retry_timer.daemon = True
                        self.retry_timer.start()
                        self.retry_delay = min(self.retry_delay*2, 60)
        self.manager = threading.Thread(target=restart, daemon=True, name='listener-manager')
        self.manager.start()

    def learn_replies(self):
        while not self.stop_event.is_set():
            self.sync_memory()
            self.update_style()
            if self.stop_event.wait(60):
                break

    def sync_memory(self):
        if not self.memory_lock.acquire(blocking=False):
            return
        try:
            cfg = self.config.get()
            if not cfg.get('memory_enabled'):
                self.memory_status = '学习已暂停；生成时不使用记忆'
                return
            account = identity(cfg['profile'])
            profile = account['corp_id']+':'+account['user_id']
            own = own_open_id(profile, account['user_id'])
            tasks = [t for t in self.store.list() if t['source']=='live'
                     and t['profile'] in (account['corp_id'], profile)
                     and not (t['kind']=='private' and t['target']==own)
                     and not system_message_category(t)
                     and t['created'] > time.time()-48*3600
                     and t['status'] not in ('dismissed', 'sent')]
            groups = {}
            for task in tasks:
                groups.setdefault((task['kind'], task['target']), []).append(task)
            batches = list(groups.values())
            if batches:
                offset = self.memory_offset % len(batches)
                batches = (batches[offset:]+batches[:offset])[:3]
                self.memory_offset += len(batches)
            failures = 0
            for batch in batches:
                if self.stop_event.is_set() or not self.config.get().get('memory_enabled'):
                    break
                task = batch[0]
                try:
                    resolved = conversation_link(dict(task, profile=profile))
                    cid = parse_qs(urlsplit(resolved['url']).query)['openConversationId'][0]
                    messages = recent_reply_messages(dict(task, profile=profile))
                    for message in messages:
                        try:
                            timestamp = datetime.strptime(message.get('createTime',''), '%Y-%m-%d %H:%M:%S').replace(tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
                        except (ValueError, TypeError):
                            continue
                        if timestamp < self.memory.since() or message.get('senderId') != own:
                            continue
                        if any(message.get('text','').strip() == t['draft'].strip() for t in batch):
                            continue
                        candidates = []
                        for original in batch:
                            if not original['created'] <= timestamp <= original['created']+24*3600:
                                continue
                            status = classify_reply(original, message, own, cid, messages)
                            if status == 'learned':
                                candidates.append((original, status))
                        # Only verified quotes or uninterrupted private adjacency establish a relation.
                        # Multiple possible questions stay out of memory entirely.
                        if len(candidates) == 1 and self.config.get().get('memory_enabled') and timestamp >= self.memory.since():
                            original, status = candidates[0]
                            self.memory.add(dict(original, profile=profile), message, status)
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
                    failures += 1
            self.memory_status = f'最近检查 {len(batches)} 个会话；{failures} 个暂不可读取。只学习启用后的已发送回复。'
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
            self.memory_status = '暂时无法核对账号或读取回复；未新增样本，下轮重试'
        finally:
            self.memory_lock.release()

    def initialize_style(self, start='', resume=False):
        cfg=self.config.get()
        if not cfg.get('memory_enabled'):raise ValueError('请先开启回复风格学习并保存配置')
        profile=self.knowledge_profile(fresh=True)
        uid=profile.split(':',1)[1]
        own=own_open_id(profile,uid)
        drafts={t['draft'].strip() for t in self.store.list() if t.get('draft')}
        self.style_history.start(profile,uid,own,start,
            allowed=lambda: not self.stop_event.is_set() and self.config.get().get('memory_enabled')
                and self.config.get()['profile']==cfg['profile'] and self.knowledge_profile()==profile,
            finished=lambda:self.update_style(force=True),drafts=drafts,resume=resume)

    def update_style(self, force=False):
        if not force and self.style_history.thread and self.style_history.thread.is_alive():return
        cfg=self.config.get()
        if self.stop_event.is_set() or not cfg.get('memory_enabled'):return
        try:
            profile=self.knowledge_profile()
            self.style_summary.update(profile,Codex(cfg.get('model','')),force=force,
                allowed=lambda: not self.stop_event.is_set() and self.config.get().get('memory_enabled')
                    and self.config.get()['profile']==cfg['profile'])
        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
            return

    def reply_style(self, task, cfg, account):
        if not cfg.get('memory_enabled') or not account.get('user_id') or not account.get('corp_id'):
            return {}
        profile=account['corp_id']+':'+account['user_id']
        if task.get('profile')!=profile:
            return {}
        return self.memory.context(dict(task,profile=profile))

    def memory_view(self):
        try:profile=self.knowledge_profile()
        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):profile=''
        samples=[s for s in self.memory.list() if s['profile']==profile]
        style=self.memory.style_view(profile)
        return dict(status=self.memory_status, samples=samples, style=style, style_profile=profile,
                    style_updating=self.style_summary.lock.locked(), style_enabled=self.config.get().get('memory_enabled'),
                    style_history={k:v for k,v in self.style_history.view(profile).items() if k not in ('cursor','seen')})

    def reconcile_reply(self, task_id, version, display=False):
        """On-demand at display/context change/adoption, never a history polling loop."""
        task = self.store.get(task_id)
        if task['version'] != version:
            raise Conflict('草稿版本已变化，请重新匹配')
        if task['source'] != 'live' or task['status'] not in ACTIVE:
            return dict(verified=False, task=task)
        if not self.reply_check_lock.acquire(blocking=False):
            raise ValueError('正在核对回复状态，请稍后重试')
        try:
            account = self.account_cache.get(task['profile'], fresh=not display)
            canonical = account.get('corp_id', '')+':'+account.get('user_id', '')
            if not account.get('user_id') or task['profile'] not in (account['corp_id'], canonical):
                self.conversation_cache.clear()
                raise ValueError('无法核对任务账号，暂停展示建议')
            scoped = dict(task, profile=canonical)
            # Independent reads after verifying the account. No display-result cache:
            # adoption always queries current account and message state again.
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix='reply-check') as pool:
                own_future = pool.submit(own_open_id, canonical, account['user_id'])
                link_future = pool.submit(self.conversation_cache.get, scoped, fresh=not display)
                messages_future = pool.submit(recent_reply_messages, scoped)
                own, link, messages = own_future.result(), link_future.result(), messages_future.result()
            cid = parse_qs(urlsplit(link['url']).query).get('openConversationId', [''])[0]
            verified = False
            for candidate in self.store.list():
                if (candidate['source'] != 'live' or candidate['status'] not in ACTIVE or
                        any(candidate[k] != task[k] for k in ('profile', 'target', 'kind'))):
                    continue
                checked, reason = reply_resolution(candidate, messages, own, cid)
                if candidate['id'] == task_id:
                    verified = checked
                if is_acknowledgement(candidate['text']):
                    reason = '确认或结束语，无需生成回复'
                if reason:
                    try:
                        self.store.resolve(candidate['id'], candidate['version'], reason)
                    except Conflict:
                        pass  # Never overwrite concurrent editing/sending decisions.
            return dict(verified=verified, task=self.store.get(task_id))
        finally:
            self.reply_check_lock.release()

    def receive_private_event(self,raw,profile,own_id):
        if raw.get('event_type',raw.get('type'))!=PRIVATE_ALL:return
        try:
            message=parse_event(raw)
            if message:self.receive(message,profile,own_id)
        finally:
            knowledge=parse_event(raw,knowledge=True)
            if knowledge:self.receive_knowledge(knowledge,profile)

    def receive(self, msg, profile, own_id, *, contact=''):
        sender_id = msg.get('sender_id')
        if not own_id or not sender_id:
            raise ValueError('无法核对消息发送人，未建立回复任务')
        if sender_id == own_id:
            return
        if system_message_category(msg):
            return
        if self.listen_enabled and self.bot_filter.is_bot(dict(msg, profile=profile)):
            return
        rules=self.config.get()['action_rules']
        inbound=dict(direct_mention=msg.get('direct_mention') is True,incoming_sender=sender_id,subscription_contact=contact,incoming_revision=rule_fingerprint(rules))
        if message_batch.collectable(msg):
            inbound['collect'] = True
        task = self.store.ingest(dict(msg, profile=profile),inbound=inbound)
        if is_acknowledgement(msg['text']):
            if task['status'] in ACTIVE:
                try:
                    self.store.resolve(task['id'], task['version'], '确认或结束语，无需生成回复')
                except Conflict:
                    pass
            return
        if self.started and task['status'] in ACTIVE:
            self.conversation_cache.warm(task)
        self.wake.set()

    def receive_knowledge(self, msg, profile):
        if not self.config.get()['knowledge_enabled']:
            return
        result=self.chat_knowledge.ingest(dict(msg,profile=profile))
        self.knowledge_status={'stored':'已增量保存业务知识','filtered':'已过滤非知识内容','duplicate':'已跳过重复内容'}[result]

    def summarize_topics(self):
        delay=15
        while not self.stop_event.wait(delay):
            progressed=self.update_topics()
            delay=.5 if progressed else 15

    def update_topics(self, force=False):
        cfg=self.config.get()
        if not cfg.get('knowledge_share') or self.stop_event.is_set() or self.store.reply_work_pending():
            return False
        with self.action_lock:
            if self.busy_senders or self.analysis_jobs or self.action_jobs:
                return False
        try:
            profile=self.knowledge_profile()
            def allowed():
                current=self.config.get()
                return (not self.stop_event.is_set() and current.get('knowledge_share') and current['profile']==cfg['profile']
                        and self.knowledge_profile()==profile)
            rebuild=self.chat_knowledge.rebuild
            if rebuild.job(profile)['status'] in ('running','paused','failed'):
                return rebuild.step(profile,None,allowed=allowed,model_factory=lambda:Codex(cfg.get('model','')),concurrency=cfg['knowledge_concurrency'])
            return self.chat_knowledge.topics.update_parallel(profile,lambda:Codex(cfg.get('model','')),force=force,allowed=allowed,concurrency=cfg['knowledge_concurrency'])
        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
            return False

    def knowledge_profile(self, fresh=False):
        try:
            account=self.account_cache.get(self.config.get()['profile'],fresh=fresh)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            raise ValueError('无法核验知识库所属账号，请检查钉钉授权后重试') from None
        if not account.get('corp_id') or not account.get('user_id'):
            raise ValueError('请先登录钉钉并核验账号')
        return account['corp_id']+':'+account['user_id']

    def sop_request(self, operation, data):
        profile = self.knowledge_profile(fresh=True)
        if operation=='list':
            return dict(profile=profile,items=self.sops.list(profile))
        key,version = data.get('id',''),data.get('version',0)
        if not isinstance(key,str) or type(version) is not int:
            raise ValueError('SOP 编号或版本无效')
        if operation=='preview':
            task = self.store.get(data['task'])
            if (task['profile']!=profile or task['version']!=data.get('taskVersion')
                    or task['status'] not in {'action_done','action_blocked','action_replied','sent','resolved'}
                    or not task.get('action',{}).get('summary')):
                raise Conflict('请刷新后选择当前账号已有处理结果的待办')
            old = None
            if key:
                old = next((r['doc'] for r in self.sops.list(profile)
                            if r['id']==key and r['version']==version),None)
                if old is None:
                    raise Conflict('原 SOP 已变化，请重新预览')
            doc = sop.summarize(task,Codex(self.config.get()['model']),old)
            if profile!=self.knowledge_profile(fresh=True) or self.store.get(task['id'])['version']!=task['version']:
                raise Conflict('账号或讨论已变化，请重新总结')
            similar = self.sops.match(profile,doc['name']+' '+doc['scene'])
            return dict(profile=profile,doc=doc,similar=similar[:5])
        if data.get('profile')!=profile:
            raise Conflict('账号已切换，请重新打开 SOP')
        if operation=='save':
            return self.sops.save(profile,data.get('doc'),key,version)
        if operation=='delete':
            return self.sops.delete(profile,key,version)
        raise KeyError()

    def knowledge_view(self, query='', offset=0):
        profile=self.knowledge_profile()
        job=self.chat_knowledge.job(profile)
        if job.get('status')=='running' and not (self.knowledge_import.thread and self.knowledge_import.thread.is_alive()):
            job['status']='paused';self.chat_knowledge.save_job(profile,job)
        job['progress']=self.chat_knowledge.progress.view(('import',profile),job.get('scanned',0),running=job['status']=='running' and not job.get('next_retry_at'),complete=job['status']=='complete')
        return dict(rebuild=self.chat_knowledge.rebuild.status(profile),topics=self.chat_knowledge.topics.list(profile,query,offset=offset),topic_status=self.chat_knowledge.topics.status(profile),stats=self.chat_knowledge.stats(profile),job=job,entries=self.chat_knowledge.search(profile,query,offset=offset),
                    concurrency=self.config.get()['knowledge_concurrency'],incremental=self.knowledge_status,enabled=self.config.get()['knowledge_enabled'],share=self.config.get()['knowledge_share'])

    def sample(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 16000:
            raise ValueError('请输入 1～16000 字符的问题')
        try:
            profile = self.knowledge_profile()
        except ValueError:
            profile = ''  # Unauthenticated trials may run, but never read account knowledge.
        task = self.store.ingest(dict(key=str(uuid.uuid4()), kind='private', target='local-sample', profile=profile,
                                     sender='本地试运行', text=text.strip(), source='sample'))
        self.wake.set()
        return task

    def dismiss_system_events(self):
        for task in self.store.list():
            if task['status'] in {'queued', 'analyzing', 'review', 'needs_project', 'failed'} and system_message_category(task):
                try:
                    self.store.dismiss(task['id'], task['version'])
                except Conflict:
                    pass

    def dismiss_bot_tasks(self):
        for task in self.store.list():
            if self.stop_event.is_set():
                break
            if task['status'] in {'queued', 'analyzing', 'review', 'needs_project', 'failed'} and self.bot_filter.is_bot(task):
                try:
                    self.store.dismiss(task['id'], task['version'])
                except Conflict:
                    pass

    def work(self):
        if self.listen_enabled:
            self.dismiss_bot_tasks()
        while not self.stop_event.is_set():
            self.sessions.expire()
            self.dispatch_auto_action()
            while self.dispatch_analysis():
                pass
            self.wake.wait(2)
            self.wake.clear()

    def dispatch_analysis(self):
        with self.action_lock:
            if self.stop_event.is_set():
                return False
            task = None
            if not self.fast_analysis:
                cfg = self.config.get()
                task = self.store.next_fast_order(self.analysis_jobs,
                    lambda t: op_approval.fast_request(t, cfg))
            fast = task is not None
            if not fast:
                # Let other work use sleeping workers' capacity, with a hard
                # bound on parked threads. CLI concurrency remains gate-limited.
                sleeping = sum(bool(_CODEX_SLOTS.remaining(thread))
                               for _, thread in self.analysis_jobs.values())
                if len(self.analysis_jobs) - bool(self.fast_analysis) >= MAX_CODEX_CALLS + min(sleeping, 4):
                    return False
                task = self.store.next_queued(running=self.analysis_senders, collecting=self.collecting)
            if not task:
                return False
            group = task.pop('_collecting', [])
            members = {t['id'] for t in group}
            key = self.store.sender_key(task)
            analyzer = self.analyzer
            # Analyzer.active_model is per task and must remain independently cancellable.
            if type(analyzer) is Analyzer and any(a is analyzer for a, _ in self.analysis_jobs.values()):
                analyzer = Analyzer(analyzer.model)

            def run():
                try:
                    if group:
                        groups = message_batch.partition(group, self.config.get()['model'])
                        if not self.stop_event.is_set():
                            self.store.finish_batch(groups)
                    else:
                        self.analyze_one(task, analyzer)
                except Conflict:
                    pass
                finally:
                    with self.action_lock:
                        self.collecting.difference_update(members)
                        self.analysis_jobs.pop(task['id'])
                        self.analysis_senders.pop(task['id'])
                        if fast:
                            self.fast_analysis = None
                    self.wake.set()

            thread = threading.Thread(target=run, daemon=True, name='analysis-'+task['id'][:8])
            self.collecting.update(members)
            self.analysis_jobs[task['id']] = (analyzer, thread)
            self.analysis_senders[task['id']] = (key, task['target'])
            if fast:
                self.fast_analysis = task['id']
            try:
                thread.start()
            except RuntimeError:
                self.collecting.difference_update(members)
                self.analysis_jobs.pop(task['id'])
                self.analysis_senders.pop(task['id'])
                if fast:
                    self.fast_analysis = None
                self.store.fail(task['id'], '分析线程启动失败，请重试')
                return False
            return True

    def match_rules(self, task, cfg, timings):
        started=time.monotonic()
        task_id=task['id']
        events=[]
        def progress(label):
            elapsed=round(time.monotonic()-started,2)
            events.append(dict(stage=label,at=elapsed))
            self.rule_progress[task_id]=(label,started)
        progress('筛选候选规则')
        try:
            options=dict(model_name=cfg.get('model',''))
            if self.rule_planner is semantic_decide:
                options['progress']=progress
            return self.rule_planner(task,cfg['action_rules'],cfg['projects'],self.store.context(task),**options)
        finally:
            self.rule_progress.pop(task_id,None)
            timings.update(seconds=round(time.monotonic()-started,2),events=events)

    @model_budget(180,'消息分析',queue_seconds=45)
    def analyze_one(self, task, analyzer):
        try:
            if task['source'] == 'live' and is_acknowledgement(task['text']):
                self.store.resolve(task['id'], task['version'], '确认或结束语，无需生成回复')
                return
            if task['source'] == 'live' and system_message_category(task):
                self.store.dismiss(task['id'], task['version'])
                return
            cfg = self.config.get()
            rules=cfg['action_rules']
            revision=rule_fingerprint(rules)
            incoming=task['snapshot']
            fresh=(task['version']==(2 if incoming.get('batch') else 1) and task['source']=='live' and incoming.get('incoming_sender')
                   and incoming.get('incoming_revision')==revision and auto_reply.monitored(cfg,task))
            timings=dict(before=round(max(0,time.time()-task['created']),2))
            preview=None
            if task['source']=='sample' and task['profile'] and rules:
                # Only the pure matcher sees a hypothetical private chat. No sender or delivery target.
                probe=dict(task,source='live',target='')
                grant=op_approval.order_grant(probe,rules) if op_approval.link_number(task['text']) else None
                if grant:
                    inquiry=op_approval.request_intent(task['text'],cfg)!='approve'
                    title='模拟核查上线单 '+op_approval.link_number(task['text'])
                    plan=dict(title=title,goal=title,missing=[],keywords=[])
                    decision=trial_decision(task,dict(revision=revision,rule_ids=[]),plan,'tools','',cfg['projects'])
                    decision['auto_pending']=True
                    plan['workflow']=decision
                    preview=dict(name=grant['name'],reply=not inquiry and grant.get('op_reply',False),operation='order',inquiry=inquiry)
                    task=self.store.start_analysis(task['id'],'')
                    self.store.finish_analysis(task['id'],dict(summary=title,action_plan=plan),
                        dict(trial_mode='tools',rule_decision=decision,rule_preview=preview))
                    return
                match=self.match_rules(probe,cfg,timings)
                ids=match.get('rule_ids',[])
                preview=dict(name='、'.join(r['name'] for r in rules if r['id'] in ids) or match['reason'],
                             reply=bool(match.get('question_rule') or any(r['id'] in ids and r.get('auto_reply') for r in rules)))
                if match['mode']=='ignore':
                    task=self.store.start_analysis(task['id'],'')
                    self.store.finish_analysis(task['id'],dict(summary='模拟命中忽略规则，不处理或回复',needs_reply=False,reply=''),
                                               dict(rule_preview=dict(preview,reply=False)))
                    return
            approval=op_approval.order_workflow(task,cfg) if fresh else None
            if approval:
                task=self.store.start_analysis(task['id'],'')
                title=('只读核查上线单 ' if approval.get('op_inquiry') else '审批 OP 上线单 ')+op_approval.link_number(task['text'])
                plan=dict(title=title,goal=title,missing=[],keywords=[],workflow=approval)
                self.store.finish_analysis(task['id'],dict(summary=title,action_plan=plan),
                                           dict(incoming,rule_decision=approval))
                return
            key=owner_review.request_key(task)
            if (key and fresh and not incoming.get('batch') and not task['project_id']
                    and owner_review.browser.target(owner_review.URL,cfg.get('browser_pages',[]))==owner_review.URL
                    and all(r['mode'] in AUTO_MODES and r['capability'] in ('auto','context')
                            for r in candidates(task,rules))):
                # Direct lookup stays read-only unless a separate fixed trigger is authorized.
                title='核查服务配置 '+key
                plan=dict(title=title,goal=task['text'],missing=[],keywords=[key])
                decision=preparation_decision(task,dict(revision=revision,reason='服务配置直查，仅核查不提交'),plan)
                decision.update(auto_pending=True,review_lookup=True,
                    instructions='按配置键精确查询审核列表，用审核单号读取详情。',
                    completion='交叉核对申请、配置和状态，仅保留核查结果和草稿。')
                grant=owner_review.grant(task,cfg)
                if grant:
                    write=bool(grant['review_account'])
                    title=plan['title']=('审核服务配置 ' if write else '核查服务配置 ')+key
                    decision=dict(mode=grant['mode'],revision=revision,rule_ids=[grant['id']],
                        rule_names=[grant['name']],review_lookup=True,review_key=key,review_write=write,
                        review_reply=grant['review_reply'],capability='context',project_id='',
                        operations=[dict(capability='context',project_id='')],auto_pending=True,
                        reason='服务配置授权规则 · '+grant['name'],instructions=decision['instructions'],
                        completion='复核唯一待审记录及审核账号，提交一次并回读，不发布。' if write else '只读核查并反馈结果。')
                plan['workflow']=decision
                timings.update(seconds=0,events=[dict(stage='服务配置直查',at=0)])
                task=self.store.start_analysis(task['id'],'',rule_timing=timings)
                self.store.finish_analysis(task['id'],dict(summary=title,action_plan=plan),
                                           dict(incoming,rule_decision=decision,rule_timing=timings))
                return
            previous=None
            if fresh and any(r['continuous'] and auto_reply.permits(r,task) and
                             (not r['keywords'] or not all(k.casefold() in task['text'].casefold() for k in r['keywords'])) for r in rules):
                previous=auto_reply.previous_turn(self.store,task,rules,revision)
                if previous:task['previous_turn']=previous
            # Samples already ran a hypothetical private match. They never
            # receive any live rule grant.
            decision=(dict(decide_rules(task,[]),revision=revision) if preview
                      else self.match_rules(task,cfg,timings))
            if decision['mode'] in AUTO_MODES or decision['mode']=='ignore':
                try:
                    account=self.account_cache.get(cfg['profile'],fresh=True)
                    active_profile=account.get('corp_id','')+':'+account.get('user_id','')
                    if not account.get('user_id') or active_profile!=task['profile']:raise ValueError('账号不一致')
                except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
                    decision.update(mode='manual',reason='无法核对规则所属账号，保留人工确认')
            if rule_fingerprint(self.config.get()['action_rules'])!=decision['revision']:
                decision.update(mode='manual',reason='规则已变化，保留人工确认')
            if decision['mode']=='ignore':
                self.store.update(task['id'],{'queued'},dict(status='dismissed',error=decision['reason'],snapshot=json.dumps(dict(incoming,rule_decision=decision),ensure_ascii=False)),task['version'])
                return
            if decision['mode'] in AUTO_MODES and task['project_id'] and task['project_id']!=decision['project_id']:
                decision.update(mode='manual',reason='手动选择的项目与自动规则不同，保留人工确认')
            if fresh and decision['mode'] in AUTO_MODES:
                if decision['mode']=='auto' and decision.get('match_evidence'):
                    decision['native_candidate']=True
                for rule in rules:
                    if ([rule['id']]==decision['rule_ids'] and auto_reply.permits(rule,task)
                            and decision.get('match_evidence') and not decision.get('prepare_required')):
                        decision.update(auto_reply=True,handoff=rule['handoff'])
                        break
            project_id=decision['project_id'] if decision['mode'] in AUTO_MODES else task['project_id']
            task = self.store.start_analysis(task['id'], project_id,rule_timing=timings)
            cfg['_reuse_goal']=bool(decision.get('prepare_required') and not previous and (
                decision.get('local_preparation') or
                (decision.get('reuse_goal') and decision.get('confirmed_write_request'))))
            if fresh and decision.get('reuse_query') and decision['mode'] in AUTO_MODES and not previous:
                cfg['_reuse_goal']=True
            cfg['_auto_rule']=decision if decision['mode'] in AUTO_MODES else None
            cfg['_action_rule']=decision if decision.get('instructions') or decision.get('question_rule') else None
            account = self.identity
            if task['source'] == 'sample':
                try:
                    account = self.account_cache.get(cfg['profile']) if task['profile'] else {}
                except (RuntimeError, OSError, subprocess.TimeoutExpired):
                    account = {}
            memory_profile = account.get('corp_id', '')+':'+account.get('user_id', '')
            eligible = account.get('user_id') and task['profile'] in (account.get('corp_id'), memory_profile)
            cfg['reply_style'] = self.reply_style(task,cfg,account)
            cfg['chat_knowledge'] = []
            cfg['_knowledge_lookup'] = (lambda query, complex_question=False: self.chat_knowledge.context(memory_profile,query,complex_question=complex_question)) if cfg.get('knowledge_share') and eligible else None
            context=self.store.context(task)
            if (previous and previous['rule'] not in decision.get('rule_ids',[])
                    and previous['rule']!=decision.get('question_rule')):
                previous=None
            if previous and (decision.get('auto_reply') or decision.get('question_rule')):
                context.append(dict(previous_turn=previous))
            result = analyzer.analyze(task, cfg, context)
            if result is None:
                self.store.needs_project(task['id'])
                return
            project_id, answer, snapshot = result
            snapshot = dict(snapshot,rule_timing=timings)
            if preview:
                snapshot['rule_preview']=preview
                if (match.get('confirmed_write_request') or match['mode'] in AUTO_MODES) and snapshot.get('trial_mode')=='manual':
                    snapshot['trial_mode']='tools'
            if cfg.get('_action_rule') or cfg.get('_auto_rule'):project_id=decision.get('project_id','')
            if rule_fingerprint(self.config.get()['action_rules'])!=decision['revision']:
                decision.update(mode='manual',reason='分析期间规则已变化，保留人工确认')
            if answer.get('reply') and business_evidence.CLAIM.search(answer['reply']):
                checked=business_evidence.guard(task,answer,[],Codex(cfg.get('model','')))
                answer.update(reply=checked['reply'],uncertainties=checked.get('uncertainties',[]))
            plan=answer.get('action_plan') or {}
            if plan and (decision.get('no_rule_match') or decision.get('prepare_required')) and rule_fingerprint(self.config.get()['action_rules'])==decision['revision']:
                decision=plan_default_action(task,decision,plan,cfg['projects'],snapshot.get('conversation_context',{}),model_name=cfg.get('model',''))
                if decision.get('default_action'):
                    project_id=decision['project_id'];plan['workflow']=decision
            if incoming.get('batch'):
                decision.pop('approval_rule',None)
            if decision.get('approval_rule'):
                if (fresh and not previous and decision.get('preparation_only')
                        and not any(r.get('op_all_private') and r['id']==decision['approval_rule'] for r in rules)
                        and op_approval.authorized(dict(task,snapshot=incoming),cfg,decision)):
                    rule=next(r for r in rules if r['id']==decision['approval_rule'])
                    plan['goal']='核实 OP 上线单并按独立授权审批一次'
                    decision.update(op_approval=True,op_reply=rule.get("op_reply",False),default_action=False,preparation_only=False,
                        prepare_required=False,rule_ids=[rule['id']],rule_names=[rule['name']],
                        instructions='核对 OP 账号、工单编号、待审批节点和手动执行方式。仅自动审批，不执行发布。',
                        completion='回读审批结果，仅保留草稿。状态不明时转人工，不重试。',
                        reason='已授权 OP 上线单审批，核验通过后提交一次')
                    decision.pop('preparation_reason',None)
                    decision.pop('question_rule',None)
                    snapshot['subscription_contact']=incoming.get('subscription_contact','')
                else:
                    decision.pop('approval_rule',None)
            if fresh and decision.get('preparation_only') and decision.get('question_rule'):
                for rule in rules:
                    if rule['id']==decision['question_rule'] and auto_reply.permits(rule,task):
                        decision.update(auto_reply=True,handoff=rule['handoff'])
            if plan and task['source']=='sample' and rule_fingerprint(self.config.get()['action_rules'])==decision['revision']:
                decision=trial_decision(task,decision,plan,snapshot.get('trial_mode'),project_id,cfg['projects'])
                if decision.get('trial'):
                    project_id=decision['project_id']
                    plan['workflow']=decision
            if (decision.get('auto_reply') and decision['mode'] in AUTO_MODES and plan.get('missing')
                    and decision.get('capability')=='context' and not previous):
                decision['clarify_only']=True
                plan.update(original_missing=plan['missing'],missing=[],goal='只向提问者追问必要的非敏感信息')
            decision['auto_pending']=decision['mode'] in AUTO_MODES and bool(plan.get('goal')) and not plan.get('missing')
            if decision['mode'] in AUTO_MODES and decision.get('capability')=='external':
                decision.update(auto_pending=False,mode='manual',reason='业务工具尚未接入，需人工处理')
            if decision['mode'] in AUTO_MODES and not decision['auto_pending']:
                decision.update(mode='manual',reason='规则命中，但处理目标不完整，需人工确认')
            if decision.get('auto_reply') and decision['mode'] in AUTO_MODES:
                snapshot.update(incoming_sender=incoming['incoming_sender'],subscription_contact=incoming.get('subscription_contact',''),previous_turn=previous)
            else:
                decision.pop('auto_reply',None)
            for field in ('batch','next_topic'):
                if field in incoming:
                    snapshot[field] = incoming[field]
            if incoming.get('incoming_sender'):
                snapshot['incoming_sender'] = incoming['incoming_sender']
            snapshot['rule_decision']=decision
            self.store.update(task['id'], {'analyzing'}, {'project_id': project_id})
            self.store.finish_analysis(task['id'], answer, snapshot)
        except Conflict:
            pass  # Dismissed while analyzing: never bring the task back.
        except Exception as exc:
            try:
                self.store.fail(task['id'], f'{type(exc).__name__}: {exc}')
            except Conflict:
                pass

    def bind_action_rules(self, data):
        from .config import validate_config
        cfg=validate_config(data)
        previous={r['id']:r for r in self.config.get()['action_rules']}
        account=None
        for rule in cfg['action_rules']:
            old=previous.get(rule['id'])
            if rule['enabled'] and (rule!=old or not rule['account']):
                if account is None:account=self.knowledge_profile(fresh=True)
                if old and old.get('account')!=account and rule.get('progress_recipients'):
                    raise ValueError('账号变更，请移除旧账号的进度汇总授权后重新配置')
                rule['account']=account
        return cfg

    def hold_auto_action(self, task, reason):
        snapshot=dict(task['snapshot']);decision=dict(snapshot.get('rule_decision') or {})
        decision.update(auto_pending=False,mode='manual',reason=reason);snapshot['rule_decision']=decision
        try:self.store.update(task['id'],{'action_ready'},dict(snapshot=json.dumps(snapshot,ensure_ascii=False),error=reason),task['version'])
        except Conflict:pass

    def dispatch_auto_action(self):
        for _ in range(MAX_ACTIONS + 1):
            if self.stop_event.is_set():return
            with self.action_lock:
                task = None
                if not self.approval_job:
                    task = self.store.next_auto_action(approval=True)
                if not task and len(self.action_jobs) - bool(self.approval_job) < MAX_ACTIONS:
                    task = self.store.next_auto_action(self.busy_senders)
            if not task:return
            try:
                self.start_action(task['id'],task['version'],task['project_id'],automatic=True)
            except ActionBusy:
                return
            except Exception:
                self.hold_auto_action(task,'自动处理未能启动（规则、账号、项目或目标发生变化），请人工确认')

    def start_action(self, task_id, version, project_id, goal=None, automatic=False, *, followup=None, review_nonce=None, discussion_nonce=None):
        if followup is not None:
            if automatic or not isinstance(followup, str) or not 1 <= len(followup.strip()) <= 4000:
                raise ValueError('请输入 1～4000 字的讨论内容')
            followup = followup.strip()
        with self.action_lock:
            if self.stop_event.is_set():raise Conflict('服务正在退出，请稍后重试')
            if task_id in self.action_jobs:raise ActionBusy('这条待办正在处理，请勿重复启动')
            task=self.store.get(task_id)
            decision=task['snapshot'].get('rule_decision') or {}
            owner_op = not automatic and op_approval.owner_request(task,followup)
            owner_at = time.time() if owner_op else None
            approval = owner_op or (automatic and task['source']=='live' and decision.get('op_approval') is True)
            if approval:
                if self.approval_job:
                    raise ActionBusy('已有审批正在核验')
            elif len(self.action_jobs) - bool(self.approval_job) >= MAX_ACTIONS:
                raise ActionBusy(f'已有 {MAX_ACTIONS} 条待办并行处理，请稍后重试')
            sender_key = self.store.sender_key(task)
            if not approval and sender_key in self.busy_senders:
                raise ActionBusy('该用户的上一条消息正在处理，请稍后重试')
            if task['version']!=version or task['status'] not in {'action_ready','action_failed','action_blocked','action_replied','action_done'}:raise Conflict('任务已变化，请刷新')
            ticket = None
            classify_review = False
            if review_nonce is not None:
                if automatic or followup is not None or task['status']!='action_blocked':
                    raise ValueError('请重新核查审核目标')
                ticket = owner_review.confirmation(task,review_nonce)
                record = ticket['record']
                review_target = (record['id'],record['key'])
                followup = f"确认本次审核通过 ID {record['id']} · {record['key']}"
            else:
                review_target,ticket = owner_review.route(task,followup,discussion_nonce)
                if (not review_target and discussion_nonce and not automatic
                        and task['status']=='action_blocked'
                        and task['action'].get('business_operation')=='owner_review'
                        and owner_review.semantic_candidate(followup)):
                    ticket = owner_review.confirmation(task,discussion_nonce)
                    record = ticket['record']
                    review_target = record['id'],record['key']
                    classify_review = True
            if task['status']=='action_done' and not followup:raise Conflict('请填写讨论内容')
            if followup:
                project_id=project_id or task['project_id']
                goal=None
            cfg=self.config.get()
            if automatic:
                current=revalidate(dict(task,previous_turn=task['snapshot'].get('previous_turn')),cfg['action_rules'],cfg['projects'],decision)
                if not decision.get('auto_pending') or current['mode'] not in AUTO_MODES or current['revision']!=decision.get('revision') or current['project_id']!=project_id:
                    raise Conflict('自动规则已变化')
            plan=dict(task['analysis'].get('action_plan') or {})
            workflow=current if automatic else plan.get('workflow') or {}
            capability=workflow.get('capability','patch')
            if capability=='external':raise ValueError('该业务工具尚未接入，请人工处理；没有执行审批或上线')
            operations=workflow.get('operations') or []
            if capability=='auto' and not operations:raise ValueError('尚未确定处理能力，请重新分析')
            project=next((p for p in cfg['projects'] if p['id']==project_id),None)
            if capability in {'local','inspect','patch'} and (not project or (capability!='local' and project.get('kind','code')!='code')):raise ValueError('请选择与处理能力相符的资料来源')
            if capability=='context':project=None
            if len(operations)>1:
                from .action_rules import validate_operations
                validate_operations(operations,dict(capability='auto',project_id=''),cfg['projects'])
                project=cfg['projects']
            if task['source']=='live':
                account=self.account_cache.get(cfg['profile'],fresh=True)
                profile=account.get('corp_id','')+':'+account.get('user_id','')
                if not account.get('user_id') or task['profile'] not in (account.get('corp_id'),profile):raise Conflict('钉钉账号已变化，不能处理其他账号的待办')
            analysis=dict(task['analysis']);plan=dict(analysis.get('action_plan') or {})
            if not plan:raise ValueError('请先识别待办')
            if goal is not None:
                if not isinstance(goal,str) or not goal.strip() or len(goal)>2000:raise ValueError('处理目标需为1～2000字符')
                plan.update(goal=goal.strip(),missing=[])
            if followup and (not plan.get('goal') or plan.get('missing')):
                plan['original_missing']=plan.get('missing',[])
                plan.update(goal=plan.get('goal') or followup, missing=[])
            if not plan.get('goal') or plan.get('missing'):raise ValueError('请补充并确认处理目标')
            if automatic and rule_fingerprint(self.config.get()['action_rules'])!=decision.get('revision'):raise Conflict('规则已变化')
            plan['workflow']=workflow
            plan['allow_patch']=capability=='patch' or any(op['capability']=='patch' for op in operations)
            if workflow and (not workflow.get('instructions') or not workflow.get('completion')):raise ValueError('请补充规则处理步骤和完成标准后重新分析')
            from .local_codex import native_rule,command
            plan['native_execution']=bool(workflow.get('native_candidate')) and native_rule(task['source'],automatic,workflow,cfg.get('action_rules',[]))
            if plan['native_execution']:
                try:command()
                except ValueError:plan['native_execution']=False
            plan['execution_mode']='auto' if automatic else 'manual'
            review_auto=automatic and workflow.get('review_lookup') and (workflow.get('review_write') or workflow.get('review_reply'))
            if (not review_target and not followup and goal is None and task['source']=='live'
                    and workflow.get('review_lookup')
                    and capability=='context' and owner_review.request_key(task)):
                review_target=(None,owner_review.request_key(task))
            plan.pop('owner_review_stage',None)
            if review_target:
                plan['owner_review_stage']='auto' if review_auto else 'intent' if classify_review else 'confirm' if ticket else 'check'
            analysis['action_plan']=plan
            task=self.store.start_action(task_id,version,project_id,analysis,followup=followup)
            runner=ActionRunner()
            if plan['native_execution']:
                runner.native_rule=next(r for r in cfg['action_rules'] if r['id']==workflow['rule_ids'][0])
            if not review_target and not approval and not plan['allow_patch'] and capability=='context' and len(operations)<=1:
                runner.sessions=self.sessions
                runner.resume_session=bool(followup)
                runner.session_revision=rule_fingerprint(cfg['action_rules'])
            if ticket and not classify_review:
                runner.review_submitting=True
            runner.browser_pages=cfg.get('browser_pages',[])
            if task['source']=='live' and runner.browser_pages and workflow.get('preparation_only') and capability=='context':
                runner.related_page=lambda:self.related_page(task,cfg)
            def release_job():
                self.action_jobs.pop(task_id, None)
                if approval:
                    self.approval_job = None
                else:
                    self.busy_senders.remove(sender_key)

            @model_budget(180,'待办分析',queue_seconds=45)
            def execute():
                try:
                    if owner_op:
                        if not op_approval.owner_command(followup):
                            runner.record('正在判断是否同意通过当前上线单')
                            runner.active=Codex(cfg.get('model',''))
                            if not owner_review.semantic_consent(followup,runner.active,order=True):
                                self.store.finish_action(task_id,task['version'],dict(blocked=True,reply='',
                                    summary='未确认通过意图，未提交审批',trace=runner.trace()))
                                return
                        # Never persist the local grant or inherit automatic delivery.
                        grant=dict(revision=decision['revision'],approval_rule=decision['rule_ids'][0],op_approval=True)
                        result=op_approval.process(self,task,grant,runner,owner_at=owner_at)
                        result.update(business_operation='op_approval',trace=runner.trace())
                        self.store.finish_action(task_id,task['version'],result)
                        return
                    if review_target:
                        if classify_review:
                            runner.record('正在判断是否同意通过当前审核单')
                            runner.active=Codex(cfg.get('model',''))
                            if not owner_review.semantic_consent(followup,runner.active):
                                result=dict(blocked=True,reply='',business_operation='owner_review',
                                            summary='未确认通过意图，本次未提交审核',review_ticket=ticket,
                                            findings=f"当前申请 ID {review_target[0]} · {review_target[1]}。后台通过后会触发审核通知。")
                                self.store.finish_action(task_id,task['version'],dict(result,trace=runner.trace()))
                                return
                            with self.action_lock:
                                if runner.cancelled:
                                    return
                                runner.review_submitting=True
                        if review_auto:
                            result=owner_review.process(self,task,runner,review_target,automatic=decision)
                            if decision['review_reply'] and result.get('reply'):
                                result['trace']=runner.trace()
                                return self.config_review_reply(dict(task,action=result,draft=result['reply']),cfg,runner)
                        else:
                            result=owner_review.process(self,task,runner,review_target,ticket)
                        result['trace']=runner.trace()
                        self.store.finish_action(task_id,task['version'],result)
                        return
                    if automatic and (decision.get('op_inquiry') or (task['source']=='sample'
                            and task['snapshot'].get('rule_preview',{}).get('operation')=='order')):
                        if self.knowledge_profile(fresh=True)!=task['profile']:
                            raise ValueError('核查账号已变化')
                        result=op_approval.preview(task,cfg,runner)
                        result['trace']=runner.trace()
                        self.store.finish_action(task_id,task['version'],result)
                        return
                    active,source=task,project
                    if not automatic and task['source'] in ('sample','live') and (followup or task.get('discussion')):
                        active,source=runner.replan(task,project,cfg['projects'],cfg['action_rules'],cfg.get('model',''))
                        if active is not task:
                            latest_cfg=self.config.get()
                            if any(latest_cfg.get(k)!=cfg.get(k) for k in ('projects','action_rules','browser_pages','profile')):
                                raise ValueError('配置已变化，请重新分析')
                    # Refresh on every turn. Keep style samples out of the persisted task and rule plan.
                    if not approval and cfg['memory_enabled'] and task.get('profile'):
                        try:
                            current_account=account if task['source']=='live' else self.account_cache.get(cfg['profile'],fresh=True)
                        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
                            current_account={}
                        runner.reply_style=self.reply_style(active,self.config.get(),current_account)
                    observations=[]
                    if automatic and task['source']=='live' and decision.get('op_approval'):
                        result=op_approval.process(self,task,decision,runner)
                        result['business_operation']='op_approval'
                        result['trace']=runner.trace()
                        notice=auto_reply.failure_notice(result)
                        if decision.get('op_reply') and (not result['blocked'] or notice):
                            if notice:result['reply']=notice
                            return self.approval_reply(dict(task,action=result,draft=result['reply']),cfg)
                        self.store.finish_action(task_id,task['version'],result)
                        return
                    if automatic and task['source']=='live' and decision.get('clarify_only'):
                        result=auto_reply.clarify(active,cfg.get('model',''))
                        result=business_evidence.guard(active,result,[],Codex(cfg.get('model','')))
                    else:
                        reference = None
                        scope = profile if task['source']=='live' else ''
                        if task['source']=='sample' and task.get('profile'):
                            try:
                                scope = self.knowledge_profile(fresh=True)
                            except ValueError:
                                pass
                        if scope and task['profile']==scope:
                            turns=[e['text'] for e in task.get('discussion',[]) if e['role']=='user']
                            query='\n'.join([task['text'],plan.get('title',''),*turns[-3:]])
                            selector=Codex(cfg.get('model',''))
                            runner.active=selector
                            if hasattr(runner,'record'):runner.record('正在匹配 SOP…')
                            with model_budget(10,'SOP 匹配'):
                                reference=self.sops.select(scope,query,selector)
                            if getattr(runner,'cancelled',False):
                                raise RuntimeError('处理已取消')
                            if reference and task['source']=='live' and runner.browser_pages and capability=='context':
                                hints=reference['doc'].get('entrances','').splitlines()
                                if hints:
                                    runner.related_page=lambda:self.related_page(task,cfg,hints)
                                    pages=runner.browser_pages
                                    runner.lookup_pages=self.store.verified_pages(scope) if pages==['*'] else pages
                        request = dict(active,sop_reference=reference['doc']) if reference else active
                        if plan.get('native_execution') and rule_fingerprint(self.config.get()['action_rules'])!=decision['revision']:
                            raise ValueError('规则已变化，请重新分析')
                        try:
                            result=runner.run(request,source,cfg.get('model',''))
                        except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:
                            if (not automatic or not decision.get('auto_reply') or plan.get('allow_patch')
                                    or runner.cancelled or self.stop_event.is_set() or isinstance(exc,Conflict)):
                                raise
                            reason='denied' if isinstance(exc,PermissionError) else 'failed'
                            result=dict(blocked=True,failed=True,feedback=reason,summary='核查失败，待人工确认',
                                        reply='',checks=[],uncertainties=[])
                        observations=getattr(runner,'observations',[])
                        verifier=Codex(cfg.get('model',''))
                        runner.active=verifier
                        if hasattr(runner,'record'):runner.record('正在核对业务结论…')
                        result=business_evidence.guard(request,result,observations,verifier)
                        if getattr(runner,'cancelled',False):
                            raise RuntimeError('处理已取消')
                        if reference:
                            result['sop_name']=reference['doc']['name']
                    if active is not task:
                        result['selected_operations']=active['analysis']['action_plan']['workflow']['operations']
                    if hasattr(runner,'trace'):
                        runner.record('分析完成，仍需补充' if result.get('blocked') else '分析完成')
                        result['trace']=runner.trace()
                    if automatic and task['source']=='live' and decision.get('auto_reply'):
                        if hasattr(runner,'record'):runner.record('正在核验自动回复内容与会话')
                        self.automatic_reply(dict(task,action=result,draft=result.get('reply','')),cfg,observations)
                    else:
                        self.store.finish_action(task_id,task['version'],result)
                except Conflict:pass
                except Exception as exc:
                    reason=str(exc) if isinstance(exc,(ValueError,RuntimeError)) else '源码、模型或补丁校验失败'
                    trace=[]
                    if hasattr(runner,'trace'):
                        runner.record('本轮处理失败')
                        trace=runner.trace()
                    try:self.store.fail_action(task_id,task['version'],'处理未完成：'+reason,trace)
                    except Conflict:pass
                finally:
                    with self.action_lock:
                        release_job()
                    self.wake.set()
            thread=threading.Thread(target=execute,daemon=True,name='action-'+task_id[:8])
            if approval:
                self.approval_job = task_id
            else:
                self.busy_senders.add(sender_key)
            self.action_jobs[task_id]=(runner,thread)
            try:
                thread.start()
            except RuntimeError:
                release_job()
                self.store.fail_action(task_id,task['version'],'处理线程启动失败，请重试')
                raise
            return task

    def action_trace(self,task_id):
        job=self.action_jobs.get(task_id)
        return job[0].trace() if job and hasattr(job[0],'trace') else []

    def scheduling_status(self, task):
        if task['id'] in self.collecting:
            return '判断是否同一问题'
        job = self.analysis_jobs.get(task['id']) or self.action_jobs.get(task['id'])
        if not job:
            if task['status']=='queued' and task['snapshot'].get('collect') and time.time()-task['created']<message_batch.QUIET:
                return '等待连续消息'
            return ''
        delay = _CODEX_SLOTS.remaining(job[1])
        if delay:
            return f'模型限流，{delay} 秒后重试'
        if task['status'] == 'queued':
            progress=self.rule_progress.get(task['id'])
            if progress:
                label,started=progress
                return f'{label} · {int(time.monotonic()-started)}秒'
            return '核对账号与规则'
        return ''

    def action_progress(self, task_id):
        job = self.action_jobs.get(task_id)
        return getattr(job[0], 'progress', '') if job else ''

    def cancel_action(self, task_id, version):
        with self.action_lock:
            job=self.action_jobs.get(task_id)
            if job and getattr(job[0],'review_submitting',False) is True:
                raise Conflict('审核已确认，正在核查提交结果，请勿重复操作')
            result=self.store.fail_action(task_id,version,'已取消处理；未应用改动，可手动重试')
            if job:job[0].cancel()
            return result

    def related_page(self,task,cfg,hints=()):
        from .browser_review import historical_page
        current=self.config.get()
        if any(current[k]!=cfg[k] for k in ('profile','browser_pages','knowledge_share')):return None
        if hints:
            pages=cfg['browser_pages']
            if len(hints)==1 and (hints[0] in pages or (pages==['*'] and sop.entrances(hints[0])==hints)):
                return hints[0]
            return None
        rows=[r['text'] for r in self.store.context(task)]
        if cfg.get('knowledge_share'):
            rows.extend(self.chat_knowledge.page_sources(task['profile']))
        return historical_page(task['text'],rows,cfg['browser_pages'],self.store.verified_pages(task['profile']))

    def latest_unanswered(self,task):
        own=own_open_id(task['profile'],task['profile'].rsplit(':',1)[-1])
        link=self.conversation_cache.get(task,fresh=True)
        cid=parse_qs(urlsplit(link['url']).query).get('openConversationId',[''])[0]
        messages=recent_reply_messages(task)
        if any(task['snapshot']['rule_decision'].get(k) for k in ('op_approval','review_lookup')):
            mid=task['event_key'].rsplit(':',1)[-1]
            if not any(m.get('conversationId')==cid and m.get('messageId')==mid
                       and (m.get('text') or '').strip()==task['text'].strip() for m in messages):
                return False
        return auto_reply.check_latest(task,messages,own,cid)

    def config_review_reply(self,task,cfg,runner):
        decision=task['snapshot']['rule_decision']
        try:
            if (not decision.get('review_reply') or not owner_review.authorized(task,cfg,decision)
                    or task['action'].get('business_operation')!='owner_review'
                    or not self.latest_unanswered(task) or self.knowledge_profile(fresh=True)!=task['profile']):
                raise ValueError('回执未通过核验')
            with self.config.lock:
                if (self.config.get()!=cfg or self.stop_event.is_set() or runner.cancelled
                        or not owner_review.authorized(task,cfg,decision)):
                    raise ValueError('配置变化')
                audit=dict(rule=decision['rule_ids'][0],sender=task['snapshot']['incoming_sender'],
                           revision=decision['revision'],kind='feedback' if task['action']['blocked'] else 'config_review',
                           send_uuid=task['send_uuid'])
                claimed=self.store.claim_automatic_reply(task,audit)
        except Exception:
            return self.store.finish_action(task['id'],task['version'],task['action'],
                                            error='服务配置回执或会话核验失败，未自动回复')
        return self.deliver(claimed)

    def approval_reply(self,task,cfg):
        decision=task['snapshot']['rule_decision']
        try:
            result=task['action']
            number,_=op_approval.authorized(task,cfg,decision,feedback_only=result.get('blocked') is True)
            code=result.get('feedback')
            if code=='reviewed' and not result['blocked']:
                expected='这张单的研发复核已通过。'
            elif code=='already' and not result['blocked']:
                expected='这个工单已经审批通过了。'
            elif result['blocked']:
                expected=auto_reply.failure_notice(result)
            else:
                with self.store.db() as db:
                    verified=db.execute('SELECT 1 FROM op_attempts WHERE number=? AND task=? AND verified=1',
                                        (number,task['id'])).fetchone()
                expected='done' if verified else ''
            if not expected or task['draft']!=expected or not self.latest_unanswered(task):
                raise ValueError('审批回执或会话未通过核验')
            if self.knowledge_profile(fresh=True)!=task['profile']:raise ValueError('账号变化')
            with self.config.lock:
                if self.config.get()!=cfg or self.stop_event.is_set():raise ValueError('配置变化')
                rules=cfg['action_rules']
                revalidate(task,rules,cfg['projects'],decision)
                rule=next(r for r in rules if r['id']==decision['approval_rule'])
                if not rule.get('op_reply'):raise ValueError('未授权回执')
                audit=dict(rule=rule['id'],sender=task['snapshot']['incoming_sender'],revision=decision['revision'],
                           kind='feedback' if result['blocked'] else 'op_approval',send_uuid=task['send_uuid'])
                claimed=self.store.claim_automatic_reply(task,audit)
        except Exception:
            return self.store.finish_action(task['id'],task['version'],task['action'],
                                            error='审批反馈或会话核验失败，未自动回复')
        return self.deliver(claimed)

    @model_budget(20,'自动回复校验')
    def automatic_reply(self, task, cfg, observations=()):
        decision=task['snapshot']['rule_decision']
        def hold(reason):
            prefix='已转人工：' if decision['handoff'] else '自动回复已停止：'
            self.store.finish_action(task['id'],task['version'],task['action'],error=prefix+reason)

        result=task['action']
        if (task['source']!='live' or not decision.get('auto_reply') or type(result.get('blocked')) is not bool
                or result.get('allow_patch') or result.get('patch') or task['analysis']['action_plan'].get('allow_patch')):
            return hold('结果不完整或需要审阅，未发送')
        try:
            business=bool(result.get('preparation_only') or decision.get('preparation_only'))
            ids=decision['rule_ids']
            notice=auto_reply.failure_notice(result)
            if business:
                if not (decision.get('question_rule') and decision.get('preparation_only') and result.get('blocked')):
                    return hold('业务操作待确认，未独立匹配沟通授权')
                ids=[decision['question_rule']]
                if not notice:
                    reply=auto_reply.business_question(task,cfg['model'])
                    if reply:
                        task=dict(task,draft=reply,business_question=True,action=dict(result,reply=reply,clarification=True))
                    elif result.get('unverified_status') and auto_reply.successful_queries(result):
                        notice=auto_reply.FEEDBACK['unverified']
                    elif decision.get('confirmed_write_request'):
                        notice=auto_reply.FEEDBACK['pending']
                    else:
                        return hold('没有需要向对方追问的必要条件，业务操作待确认')
            elif notice:
                pass
            elif result.get('fallback_reply') or not task['draft'].strip():
                return hold('结果不完整或需要审阅，未发送')
            elif result.get('unverified_status'):
                return hold('业务结论缺少本轮证据，未发送')
            elif decision.get('clarify_only'):
                if not result.get('clarification') or not task['draft'].strip().endswith(('？','?')):
                    return hold('未形成可发送的澄清问题')
            elif decision.get('live_query') and not auto_reply.successful_queries(result) and not task['draft'].strip().endswith(('？','?')):
                return hold('实时问题缺少成功的只读查询记录，未发送')
            elif (result.get('blocked') or result.get('uncertainties')) and result.get('findings') and not task['draft'].strip().endswith(('？','?')):
                reply=auto_reply.concise_reply(task,cfg['model'])
                if not reply:
                    return hold('未形成可独立核实的部分回复，未发送')
                if business_evidence.CLAIM.search(reply) and not business_evidence.verified(
                        task['text'],reply,observations,Codex(cfg['model'])):
                    return hold('部分答复的业务结论缺少直接证据，未发送')
                task=dict(task,draft=reply,action=dict(result,reply=reply))
            if notice:
                # The fixed notice is the entire outbound text. Never send a failed draft.
                task=dict(task,draft=notice,action=dict(result,reply=notice))
                kind='feedback'
            else:
                scoped=auto_reply.progress_scope(task,cfg['action_rules'],decision['rule_ids'])
                kind=auto_reply.safe_answer(dict(task,progress_scope=scoped),cfg['model'])
                if not kind:
                    return hold('回复内容未通过独立核查，未发送')
            sender=task['snapshot']['incoming_sender']
            if not self.latest_unanswered(task):
                return hold('无法确认原消息仍是最新且未回复，未发送')
            if self.knowledge_profile(fresh=True)!=task['profile']:
                return hold('登录账号已变化，未发送')
            with self.config.lock:
                current=self.config.get()
                rules=current['action_rules']
                if current!=cfg or self.stop_event.is_set():
                    return hold('配置有变或服务正在退出，未发送')
                rule=next(r for r in rules if [r['id']]==ids)
                if business:
                    from .action_rules import candidates
                    if kind not in ('clarification','feedback') or rule not in candidates(dict(task,previous_turn=task['snapshot'].get('previous_turn')),rules):
                        return hold('未能复核追问授权')
                if not auto_reply.permits(rule,task) or not auto_reply.monitored(current,task):
                    return hold('规则已不适用，未发送')
                revalidate(dict(task,previous_turn=task['snapshot'].get('previous_turn')),rules,current['projects'],decision)
                audit=dict(rule=rule['id'],sender=sender,revision=decision['revision'],kind=kind,send_uuid=task['send_uuid'])
                claimed=self.store.claim_automatic_reply(task,audit)
        except Exception:
            return hold('无法核验账号、会话或草稿，未发送')
        self.deliver(claimed)

    def approve(self, task_id, version, confirmed):
        return self.deliver(self.store.claim_send(task_id, version, confirmed))

    def deliver(self, task):
        task_id=task['id']
        try:
            receipt = self.sender(task)
        except Exception:
            return self.store.send_unknown(task_id)
        return self.store.sent(task_id, receipt)

    def conversation(self, task_id):
        return self.conversation_cache.get(self.store.get(task_id))

    def activity(self):
        cfg = self.config.get()
        result = dict(enabled=cfg['notifications'] or cfg['assistant_avatar'],
                      show_avatar=cfg['assistant_avatar'], animate_avatar=cfg['assistant_avatar'], total=0, items=[])
        if not cfg['notifications']:
            return result
        phases = {'queued': '发现待处理消息', 'analyzing': '处理中', 'review': '待确认',
                  'needs_project': '需要介入', 'failed': '需要介入', 'send_unknown': '需要介入', 'action_ready':'待开始处理', 'action_running':'正在处理待办', 'action_done':'处理结果待查看', 'action_blocked':'需要补充', 'action_failed':'处理未完成'}
        tasks = [t for t in self.store.latest_live_conversations() if t['status'] in phases]
        for task in tasks:
            status = task['status']
            phase=phases[status]
            policy=task['snapshot'].get('rule_decision',{})
            if policy.get('auto_reply') and status in ('action_failed','action_blocked','action_done'):
                if not policy.get('handoff',True):continue
                if task['error']:phase='需人工处理'
            detail = {'queued': task['text'], 'analyzing': '正在匹配项目、分析问题与相关代码…',
                      'review': task['draft'], 'needs_project': '请选择项目后继续分析',
                      'failed': '分析失败，点击查看详情并重试',
                      'send_unknown': '发送结果不明确，请在钉钉核实',
                      'action_ready':(task['analysis'].get('action_plan') or {}).get('title','待办任务'),
                      'action_running':'正在检查代码并生成修复建议；未发送、未上线',
                      'action_done':task.get('action',{}).get('summary','点击查看处理结果'),
                      'action_blocked':task.get('action',{}).get('summary','请补充任务目标'),
                      'action_failed':'处理未完成，点击查看并重试' }[status]
            detail = ' '.join(detail.split())
            result['items'].append(dict(id=task['id'], version=task['version'], sender=task['sender'],
                                       kind=task['kind'], phase=phase, status=status,
                                       text=task['text'], target=task['target'], profile=task['profile'],
                                       detail=detail[:120]+('…' if len(detail)>120 else '')))
        result['total']=len(result['items'])
        return result

    def status(self):
        return {'identity': self.identity, 'connection_error': self.connection_error,
                'listeners': [x.status() for x in self.listeners],
                'private_coverage': {'all': '所有人私聊，无需配置联系人', 'contacts': '仅配置的联系人', 'off': '私聊监听已关闭'}[self.config.get()['private_mode']],
                'model_note': '问题及选中的代码片段会发送给 Codex 模型服务进行分析。'}

    def stop(self):
        self.knowledge_import.pause()
        self.started = False
        self.conversation_cache.close()
        self.auth.close()
        self.codex_auth.close()
        self.style_summary.close()
        self.chat_knowledge.topics.close()
        self.chat_knowledge.rebuild.close()
        self.style_history.close()
        self.stop_event.set()
        self.wake.set()
        with self.action_lock:
            jobs=list(self.action_jobs.values()) + list(self.analysis_jobs.values())
        for runner,thread in jobs:
            if hasattr(runner, "cancel"):
                runner.cancel()
        deadline=time.monotonic()+3
        for runner,thread in jobs:
            thread.join(timeout=max(0,deadline-time.monotonic()))
        with self.listener_lock:
            if self.retry_timer:
                self.retry_timer.cancel()
            for listener in self.listeners:
                listener.stop()
        if self.worker:
            self.worker.join(timeout=5)
        if self.memory_worker:
            self.memory_worker.join(timeout=2)
        if self.topic_worker:
            self.topic_worker.join(timeout=2)
