import json
import mimetypes
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from .store import Conflict
from . import rule_permissions
from .directories import choose_directory
from .setup import setup_status


WEB = Path(__file__).resolve().parent.parent/'web'


def make_server(service, port=8765):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'DingCode/1'

        def log_message(self, *_):
            pass  # Never log incoming message bodies or session tokens.

        def respond(self, code, value, content_type='application/json; charset=utf-8'):
            data = json.dumps(value, ensure_ascii=False).encode() if not isinstance(value, bytes) else value
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(data)

        def authorized(self, write=False):
            hosts = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            if self.headers.get('Host') not in hosts:
                return False
            origin = self.headers.get('Origin')
            if origin and origin not in {f'http://{h}' for h in hosts}:
                return False
            if write:
                return secrets.compare_digest(self.headers.get('X-Assistant-Token', ''), service.token)
            return True

        def do_GET(self):
            if not self.authorized():
                self.respond(403, {'error': '仅允许本地审核页面访问'})
                return
            path = urlsplit(self.path).path
            try:
                if path == '/api/health':
                    self.respond(200, {'product': 'DingCodeAssistant', 'protocol': 1})
                elif path == '/api/capabilities':
                    from .local_codex import overview
                    from .browser_review import status
                    from .analysis import inference_status
                    runtime=inference_status(service.config.get().get('model',''))
                    self.respond(200, dict(overview(), playwright=status(),inference=runtime))
                elif path == '/api/setup':
                    self.respond(200, dict(setup_status(), auth=service.auth.status(), codex_auth=service.codex_auth.status()))
                elif path == '/api/state':
                    self.respond(200, dict(token=service.token, config=service.config.get(), status=service.status()))
                elif path == '/api/memory':
                    self.respond(200, service.memory_view())
                elif path == '/api/chat-knowledge':
                    query=parse_qs(urlsplit(self.path).query)
                    self.respond(200, service.knowledge_view(query.get('q',[''])[0],int(query.get('offset',['0'])[0])))
                elif path == '/api/activity':
                    self.respond(200, service.activity())
                elif path.startswith('/api/tasks/') and path.endswith('/progress') and len(path.split('/'))==5:
                    self.respond(200, service.action_trace(path.split('/')[3]))
                elif path.startswith('/api/tasks/') and path.endswith('/conversation') and len(path.split('/')) == 5:
                    self.respond(200, service.conversation(path.split('/')[3]))
                elif path == '/api/tasks':
                    tasks = []
                    for t in service.store.list():
                        item = {k: v for k, v in t.items() if k not in ('analysis', 'snapshot', 'draft', 'receipt', 'action', 'reply_history')}
                        item['reply_count'] = len(t.get('reply_history', []))
                        # Native image matching needs only a verified current ID and
                        # the closest context anchor, not the full analysis snapshot.
                        snapshot = t.get('snapshot') or {}
                        context = snapshot.get('conversation_context') or {}
                        if '[图片消息](mediaId=' in t.get('text', '') and context.get('current'):
                            item['snapshot'] = {
                                'images': {'count': (snapshot.get('images') or {}).get('count', 0)},
                                'conversation_context': {
                                    'current': {'message_id': context['current'].get('message_id', '')},
                                    'nearby': [{'text': m.get('text', '')} for m in (context.get('nearby') or [])[-1:]]}}
                        if t.get('status')=='action_running':
                            item['progress']=service.action_progress(t['id'])
                        if t.get('status') in ('queued','analyzing','action_running'):
                            item['scheduling'] = service.scheduling_status(t)
                        tasks.append(item)
                    self.respond(200, tasks)
                elif path.startswith('/api/tasks/') and len(path.split('/')) == 4:
                    task=service.store.get(path.rsplit('/', 1)[1])
                    if task['status'] in ('queued','analyzing','action_running'):
                        task['scheduling'] = service.scheduling_status(task)
                    if task['status']=='action_running':
                        task['progress']=service.action_progress(task['id'])
                        task['trace']=service.action_trace(task['id'])
                    self.respond(200, task)
                elif path in ('/', '/app.js', '/style.css'):
                    file = WEB/('index.html' if path == '/' else path[1:])
                    self.respond(200, file.read_bytes(), (mimetypes.guess_type(str(file))[0] or 'text/plain')+'; charset=utf-8')
                else:
                    self.respond(404, {'error': '未找到页面'})
            except KeyError:
                self.respond(404, {'error': '任务不存在'})
            except ValueError as exc:
                self.respond(400, {'error': str(exc)})

        def do_POST(self):
            if not self.authorized(write=True):
                self.respond(403, {'error': '页面认证失败，请刷新本地页面'})
                return
            try:
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                    raise ValueError('请求需要 JSON 格式')
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 200000:
                    raise ValueError('请求大小无效')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('请求必须是对象')
                path = urlsplit(self.path).path
                if path.startswith('/api/sops/'):
                    result = service.sop_request(path.split('/')[-1],data)
                elif path == '/api/capabilities/browser-pages':
                    with service.config.lock:
                        result = service.config.save(dict(service.config.get(),browser_pages=data['browser_pages']))
                elif path == '/api/capabilities/playwright':
                    from .browser_review import review,authorize,disconnect
                    operation=data.get('operation','test')
                    if operation=='remember':result=authorize()
                    elif operation=='forget':result=disconnect()
                    elif operation=='test':result={'message':review()}
                    else:raise ValueError('未知的浏览器操作')
                elif path == '/api/capabilities/native':
                    from .local_codex import native_handoff
                    result = {'url': native_handoff(data.get('goal'))}
                elif path == '/api/capabilities/chrome':
                    from .local_codex import chrome_handoff
                    result = {'url': chrome_handoff(data.get('goal'))}
                elif path == '/api/rules/preview':
                    result=rule_permissions.preview(data.get('action_rules'),data.get('projects',[]),
                                                    service.config.get()['action_rules'])
                elif path == '/api/config':
                    with service.config.lock:
                        previous = service.config.get()
                        data['browser_pages'] = previous['browser_pages']
                        confirmation=data.pop('rule_confirmation',None)
                        if confirmation is not None or data.get('action_rules')!=previous['action_rules']:
                            data['action_rules']=rule_permissions.confirm(data.get('action_rules'),
                                data.get('projects',[]),previous['action_rules'],confirmation)
                        result = service.config.save(service.bind_action_rules(data))
                    if previous['profile'] != result['profile']:
                        service.knowledge_import.pause()
                    if result['memory_enabled'] and not previous.get('memory_enabled'):
                        service.memory.resume()
                    if any(previous[key] != result[key] for key in ('profile', 'listen_at', 'private_mode', 'contacts', 'knowledge_enabled')):
                        service.restart_listeners()
                elif path == '/api/auth':
                    result = service.auth.cancel() if data.get('action') == 'cancel' else service.auth.start(data.get('action'), service.config.get()['profile'])
                elif path == '/api/codex-auth':
                    result = service.codex_auth.cancel() if data.get('action') == 'cancel' else service.codex_auth.start(data.get('action'))
                elif path == '/api/directories/select':
                    result = choose_directory(data.get('initial', ''))
                elif path == '/api/memory':
                    action = data.get('action')
                    if action == 'clear':
                        service.style_history.clear()
                    elif action == 'remove':
                        service.memory.remove(data.get('id', ''))
                    elif action == 'confirm':
                        service.memory.confirm(data.get('id', ''))
                    elif action in ('initialize_style','retry_style'):
                        service.initialize_style(data.get('start',''),resume=action=='retry_style')
                    elif action == 'save_style':
                        profile=service.knowledge_profile(fresh=True)
                        if data.get('profile')!=profile:raise ValueError('账号已变化，请刷新后再保存')
                        service.memory.save_style(profile,data.get('text'),data.get('updated'))
                    elif action == 'summarize':
                        import threading
                        threading.Thread(target=service.update_style, kwargs={'force':True}, daemon=True).start()
                    elif action == 'sync':
                        import threading
                        threading.Thread(target=service.sync_memory, daemon=True).start()
                    else:
                        raise ValueError('未知记忆操作')
                    result = service.memory_view()
                elif path == '/api/chat-knowledge':
                    profile=service.knowledge_profile(fresh=True)
                    action=data.get('action')
                    if action in ('initialize','resume'):
                        service.knowledge_import.start(profile,data.get('start','1970-01-01'),resume=action=='resume')
                    elif action in ('rebuild','rebuild_pause','rebuild_resume'):
                        if action!='rebuild_pause' and not service.config.get()['knowledge_share']:
                            raise ValueError('请先开启允许 Codex 引用与总结')
                        if action=='rebuild':service.chat_knowledge.rebuild.start(profile)
                        else:service.chat_knowledge.rebuild.control(profile,resume=action=='rebuild_resume')
                    elif action=='summarize':
                        import threading
                        threading.Thread(target=service.update_topics,kwargs={'force':True},daemon=True).start()
                    elif action=='pause':
                        service.knowledge_import.pause()
                    elif action=='remove':
                        service.chat_knowledge.remove(profile,data.get('id',''))
                    else:
                        raise ValueError('未知知识库操作')
                    result=service.knowledge_view()
                elif path == '/api/reconnect':
                    service.restart_listeners()
                    result = {'ok': True}
                elif path == '/api/sample':
                    result = service.sample(data.get('text'))
                elif path.startswith('/api/tasks/'):
                    parts = path.split('/')
                    if len(parts) != 5:
                        raise KeyError()
                    task_id, action = parts[3:]
                    version = data.get('version')
                    if type(version) is not int:
                        raise ValueError('缺少审核版本，请刷新页面')
                    if action == 'discuss':
                        result = service.start_action(task_id, version, data.get('project_id',''), followup=data.get('text') or '', discussion_nonce=data.get('discussion_nonce'))
                    elif action == 'confirm-review':
                        result = service.start_action(task_id,version,'',review_nonce=data.get('nonce') or '')
                    elif action == 'start-action':
                        result = service.start_action(task_id, version, data.get('project_id',''), data.get('goal'))
                    elif action == 'cancel-action':
                        result = service.cancel_action(task_id, version)
                    elif action == 'reconcile':
                        purpose = data.get('purpose', 'adopt')
                        if purpose not in ('display', 'adopt'):
                            raise ValueError('无效的校验用途')
                        result = service.reconcile_reply(task_id, version, display=purpose == 'display')
                    elif action == 'draft':
                        result = service.store.edit_draft(task_id, version, data.get('text'))
                    elif action == 'send':
                        result = service.approve(task_id, version, data.get('confirmed'))
                    elif action == 'dismiss':
                        result = service.store.dismiss(task_id, version)
                    elif action == 'analyze':
                        project_id = data.get('project_id', '')
                        if project_id not in {'', *(p['id'] for p in service.config.get()['projects'])}:
                            raise ValueError('请选择已配置的项目')
                        result = service.store.requeue(task_id, version, project_id)
                        service.wake.set()
                    else:
                        raise KeyError()
                else:
                    raise KeyError()
                self.respond(200, result)
            except Conflict as exc:
                self.respond(409, {'error': str(exc)})
            except (ValueError, TypeError) as exc:
                self.respond(400, {'error': str(exc)})
            except KeyError:
                self.respond(404, {'error': '任务或操作不存在'})
            except Exception:
                self.respond(500, {'error': '本地服务处理失败，请刷新后查看任务状态'})

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    return server
