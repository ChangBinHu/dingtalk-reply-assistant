import secrets
import subprocess
import threading
import uuid

from .analysis import Analyzer
from .config import Config
from .dingtalk import Listener, consume_specs, identity, send_message, conversation_link
from .store import Conflict, Store


class Service:
    def __init__(self, state_dir, sender=None, analyzer=None):
        self.state_dir = state_dir
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        state_dir.chmod(0o700)
        self.config = Config(state_dir/'config.json')
        self.store = Store(state_dir/'tasks.db')
        self.token = secrets.token_urlsafe(32)
        self.sender = sender or send_message
        self.analyzer = analyzer or Analyzer()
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

    def start(self, listen=True):
        self.listen_enabled = listen
        self.store.recover()
        self.worker = threading.Thread(target=self.work, daemon=True, name='analysis-worker')
        self.worker.start()
        if listen:
            self.restart_listeners()

    def restart_listeners(self):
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
                try:
                    self.identity = identity(cfg['profile'])
                    profile = self.identity['corp_id']
                    cfg['profile'] = profile
                    self.connection_error = ''
                    self.retry_delay = 2
                    for name, args in consume_specs(cfg):
                        listener = Listener(name, args, lambda msg, p=profile: self.receive(msg, p))
                        self.listeners.append(listener)
                        listener.start()
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    self.connection_error = str(exc)[:300]
                    if not self.stop_event.is_set():
                        self.retry_timer = threading.Timer(self.retry_delay, self.restart_listeners)
                        self.retry_timer.daemon = True
                        self.retry_timer.start()
                        self.retry_delay = min(self.retry_delay*2, 60)
        self.manager = threading.Thread(target=restart, daemon=True, name='listener-manager')
        self.manager.start()

    def receive(self, msg, profile):
        self.store.ingest(dict(msg, profile=profile))
        self.wake.set()

    def sample(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 16000:
            raise ValueError('请输入 1～16000 字符的问题')
        task = self.store.ingest(dict(key=str(uuid.uuid4()), kind='private', target='local-sample',
                                     sender='本地试运行', text=text.strip(), source='sample'))
        self.wake.set()
        return task

    def work(self):
        while not self.stop_event.is_set():
            task = self.store.next_queued()
            if not task:
                self.wake.wait(2)
                self.wake.clear()
                continue
            try:
                cfg = self.config.get()
                task = self.store.start_analysis(task['id'], task['project_id'])
                result = self.analyzer.analyze(task, cfg, self.store.context(task))
                if result is None:
                    self.store.needs_project(task['id'])
                    continue
                project_id, answer, snapshot = result
                self.store.update(task['id'], {'analyzing'}, {'project_id': project_id})
                self.store.finish_analysis(task['id'], answer, snapshot)
            except Conflict:
                pass  # Dismissed while analyzing: never bring the task back.
            except Exception as exc:
                try:
                    self.store.fail(task['id'], f'{type(exc).__name__}: {exc}')
                except Conflict:
                    pass

    def approve(self, task_id, version, confirmed):
        task = self.store.claim_send(task_id, version, confirmed)
        try:
            receipt = self.sender(task)
        except Exception:
            return self.store.send_unknown(task_id)
        return self.store.sent(task_id, receipt)

    def conversation(self, task_id):
        return conversation_link(self.store.get(task_id))

    def activity(self):
        cfg = self.config.get()
        result = dict(enabled=cfg['notifications'], show_avatar=cfg['assistant_avatar'], total=0, items=[])
        if not result['enabled']:
            return result
        phases = {'queued': '发现待处理消息', 'analyzing': '处理中', 'review': '待确认',
                  'needs_project': '需要介入', 'failed': '需要介入', 'send_unknown': '需要介入'}
        tasks = sorted((t for t in self.store.list() if t['source'] == 'live' and t['status'] in phases),
                       key=lambda t: t['updated'], reverse=True)
        result['total'] = len(tasks)
        for task in tasks:
            status = task['status']
            detail = {'queued': task['text'], 'analyzing': '正在匹配项目、分析问题与相关代码…',
                      'review': task['draft'], 'needs_project': '请选择项目后继续分析',
                      'failed': '分析失败，点击查看详情并重试',
                      'send_unknown': '发送结果不明确，请在钉钉核实' }[status]
            detail = ' '.join(detail.split())
            result['items'].append(dict(id=task['id'], version=task['version'], sender=task['sender'],
                                       kind=task['kind'], phase=phases[status], status=status,
                                       text=task['text'], target=task['target'], profile=task['profile'],
                                       detail=detail[:120]+('…' if len(detail)>120 else '')))
        return result

    def status(self):
        return {'identity': self.identity, 'connection_error': self.connection_error,
                'listeners': [x.status() for x in self.listeners],
                'private_coverage': {'all': '所有人私聊，无需配置联系人', 'contacts': '仅配置的联系人', 'off': '私聊监听已关闭'}[self.config.get()['private_mode']],
                'model_note': '问题及选中的代码片段会发送给 Codex 模型服务进行分析。'}

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if hasattr(self.analyzer, 'cancel'):
            self.analyzer.cancel()
        with self.listener_lock:
            if self.retry_timer:
                self.retry_timer.cancel()
            for listener in self.listeners:
                listener.stop()
        if self.worker:
            self.worker.join(timeout=5)
