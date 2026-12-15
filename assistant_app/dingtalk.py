"""Only this adapter can send, and only the review service calls send_message."""
import json
import subprocess
import threading
import time
from urllib.parse import urlencode
from .runtime import dws_command
from .system_messages import system_message_category


AT = 'user_im_message_receive_at'
GROUP_ALL = 'user_im_message_receive_group_all'
PRIVATE = 'user_im_message_receive_o2o'
PRIVATE_ALL = 'user_im_message_receive_o2o_all'


def parse_event(raw, knowledge=False):
    kind = raw.get('event_type', raw.get('type', ''))
    if kind not in (AT, GROUP_ALL, PRIVATE, PRIVATE_ALL):
        return None
    data = raw.get('data', {})
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError('消息 data 不是对象')
    if data.get('subject', {}).get('isSelfLoop') and not knowledge:
        return None
    if raw.get('projection_error'):
        raise ValueError('事件投影失败，未建立回复任务')
    body = data.get('payload', {}).get('body', {})
    if 'data' not in raw:
        body = dict(openConversationId=raw.get('conversation_id'),
                    senderOpenDingTalkId=raw.get('sender_open_dingtalk_id'),
                    openMessageId=raw.get('message_id'), sender=raw.get('sender'),
                    content=raw.get('content'))
    target = body.get('openConversationId') if kind in (AT, GROUP_ALL) else body.get('senderOpenDingTalkId')
    message_id = body.get('openMessageId') or raw.get('event_id') or raw.get('id')
    if not isinstance(target, str) or not target or not isinstance(message_id, str) or not message_id:
        raise ValueError('缺少可验证的消息 ID 或回复目标，未建立回复任务')
    content = body.get('content', '')
    if isinstance(content, str) and content.lstrip().startswith('{'):
        try:
            content = json.loads(content)
        except json.JSONDecodeError:
            pass
    if isinstance(content, dict):
        content = content.get('text', content.get('content', ''))
        if isinstance(content, dict):
            content = content.get('content', '')
    # DWS currently exposes mention text, not a structured at-all flag.
    # Only inspect the current message body, never nested quotes/forwards.
    if kind == GROUP_ALL and not knowledge and (not isinstance(content, str) or '@所有人' not in content):
        return None
    if not isinstance(content, str) or not content.strip():
        content = '[非文本消息：请在钉钉查看原消息，并补充问题文字后分析]'
    sender = body.get('sender', '未知联系人')
    if not isinstance(sender, str):
        sender = '未知联系人'
    message = dict(key=f'{target}:{message_id}', kind='group' if kind in (AT, GROUP_ALL) else 'private',
                target=target, sender=sender, sender_id=body.get('senderOpenDingTalkId', ''), text=content[:16000], source='live')
    if kind==AT and not knowledge and '@所有人' not in content and '@全体成员' not in content:
        message['direct_mention']=True
    if knowledge:
        message['quoted']=body.get('quotedMessage')
        message['key']=message_id
        message['target']=body.get('openConversationId') or target
        message['timestamp']=str(raw.get('event_born_time') or raw.get('received_at_unix_ms') or '')
    return None if system_message_category(message) else message


def prefix(profile):
    return [dws_command()] + (['--profile', profile] if profile else [])


def consume_specs(config):
    specs = []
    base = prefix(config.get('profile', '')) + ['event', 'consume']
    if config.get('listen_at', True):
        specs.append(('全部群 @我', base+[AT, '--flatten', '--format', 'ndjson']))
        specs.append(('全部群 @所有人', base+[GROUP_ALL, '--query', '@所有人', '--flatten', '--format', 'ndjson']))
    mode = config.get('private_mode', 'contacts')
    if mode == 'all':
        specs.append(('所有人私聊', base+[PRIVATE_ALL, '--flatten', '--format', 'ndjson']))
    elif mode == 'contacts':
        for contact in config.get('contacts', []):
            specs.append((f"私聊 · {contact['name']}", base+[PRIVATE, '--user', contact['user_id'], '--flatten', '--format', 'ndjson']))
    return specs


def conversation_link(task):
    """Resolve IDs with the task's account; never send or search by display name."""
    if (task.get('source') != 'live' or task.get('kind') not in ('private', 'group')
            or not task.get('target')):
        raise ValueError('该任务缺少真实会话信息，请在审核页查看')
    profile = task.get('profile', '')
    if not profile:
        try:
            account = identity('')
            if not account.get('user_id'):
                raise ValueError('无法确认当前钉钉账号，请重新登录')
            profile = account['corp_id'] + ':' + account['user_id']
        except (RuntimeError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            raise ValueError('读取钉钉登录状态失败，请重新登录后重试') from exc
    flag = '--conversation-id' if task['kind'] == 'group' else '--open-dingtalk-id'
    try:
        result = subprocess.run(prefix(profile)+['chat', 'conversation-info', flag,
                                task['target'], '--format', 'json'],
                                capture_output=True, text=True, timeout=15)
        # Decode only a known error code; never display raw CLI diagnostics or
        # execute the permission-grant command suggested by the upstream service.
        for output in (result.stderr, result.stdout):
            try:
                diagnostic = json.loads(output)
            except (json.JSONDecodeError, TypeError):
                continue
            error = diagnostic.get('error') if isinstance(diagnostic, dict) else None
            if isinstance(error, dict) and error.get('server_error_code') == 'CrossOrgPermissionDenied':
                raise ValueError('钉钉接口要求跨组织读取权限，当前账号尚未授权。该会话暂不能通过助手跳转；可在钉钉中手动打开，或查看审核详情。这不代表登录失效。')
        data = json.loads(result.stdout) if not result.returncode else {}
        info = data.get('result', {}).get('conversationInfo', {})
        cid = info.get('openConversationId')
        if (data.get('success') is not True or not isinstance(cid, str) or not cid.startswith('cid')
                or len(cid)>512 or any(c.isspace() for c in cid)
                or info.get('singleChat') is not (task['kind'] == 'private')
                or (task['kind'] == 'group' and cid != task['target'])):
            raise ValueError('无法确认对应的钉钉会话，请检查登录账号或查看审核详情')
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError, AttributeError) as exc:
        raise ValueError('读取钉钉会话失败，请检查登录状态后重试') from exc
    return dict(url='dingtalk://dingtalkclient/page/conversation?'+urlencode({'openConversationId': cid}),
                title=info.get('title') or task.get('sender', '钉钉对话'))


def send_args(task, profile):
    if task['kind'] not in ('group', 'private'):
        raise ValueError('未知目标类型')
    flag = '--group' if task['kind'] == 'group' else '--open-dingtalk-id'
    return prefix(profile)+['chat', '+messages-send', '--as', 'user', '--yes', '--wait-delivery', flag, task['target'],
                            '--text', task['draft'], '--uuid', task['send_uuid'], '--format', 'json']


def send_message(task):
    result = subprocess.run(send_args(task, task['profile']), capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError('钉钉发送命令失败，请在钉钉核实是否送达')
    data = json.loads(result.stdout)
    receipt = data.get('data', data)
    if (data.get('success') is False or data.get('ok') is False
            or data.get('outcome', 'success') != 'success'
            or not isinstance(receipt, dict)
            or receipt.get('deliveryStatus') != 'delivered'
            or not receipt.get('openMessageId')
            or receipt.get('idempotencyKey') != task['send_uuid']):
        raise RuntimeError('钉钉没有返回明确送达回执')
    return json.dumps({'success': True, 'confirmed_at': time.time()}, ensure_ascii=False)


def identity(profile):
    result = subprocess.run(prefix(profile)+['auth', 'status', '--format', 'json'],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError('读取钉钉登录状态失败，请运行 dws auth status')
    data = json.loads(result.stdout)
    if not data.get('authenticated') or not data.get('corp_id'):
        raise RuntimeError('钉钉未登录，请运行 dws auth login')
    return {k: data.get(k, '') for k in ('corp_id', 'corp_name', 'user_id', 'user_name')}


class Listener:
    def __init__(self, name, args, on_message, parser=parse_event):
        self.name, self.args, self.on_message = name, args, on_message
        self.parser = parser
        self.stop_event = threading.Event()
        self.process = None
        self.thread = None
        self.state = 'starting'
        self.error = ''
        self.received = 0
        self.last_event_at = None

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name=self.name)
        self.thread.start()

    def read_status(self, proc, ready):
        for line in proc.stderr:
            if '[event] ready' in line:
                self.state, self.error = 'listening', ''
                ready.set()
            elif 'Error' in line or 'error:' in line.lower():
                self.error = '钉钉订阅报错，请检查登录、组织及事件权限（dws event status）'

    def run(self):
        delay = 2
        while not self.stop_event.is_set():
            proc = None
            unclosed = False
            ready = threading.Event()
            status_thread = None
            try:
                self.state = 'connecting'
                proc = subprocess.Popen(self.args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, bufsize=1)
                self.process = proc
                ready = threading.Event()
                status_thread = threading.Thread(target=self.read_status, args=(proc, ready), daemon=True)
                status_thread.start()
                deadline = time.monotonic()+40
                while not ready.wait(.2):
                    if self.stop_event.is_set() or proc.poll() is not None:
                        break
                    if time.monotonic() > deadline:
                        raise RuntimeError('订阅 40 秒内未就绪，请检查网络或钉钉授权')
                if ready.is_set():
                    delay = 2
                    while not self.stop_event.is_set():
                        line = proc.stdout.readline(1048577)
                        if not line:
                            break
                        if len(line) > 1048576:
                            raise ValueError('事件超过大小限制')
                        try:
                            msg = self.parser(json.loads(line))
                            if msg:
                                self.on_message(msg)
                                self.received += 1
                                self.last_event_at = time.time()
                        except (ValueError, TypeError, AttributeError) as exc:
                            self.error = '收到无法解析的消息事件: '+str(exc)[:160]
                if not self.stop_event.is_set():
                    self.error = self.error or '事件连接中断，正在重连'
            except (OSError, RuntimeError, ValueError):
                self.error = '无法建立事件连接，请检查 dws、网络和登录状态'
            finally:
                if proc:
                    if proc.poll() is None:
                        proc.terminate()  # consume gracefully cleans up its own subscription.
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        self.error = '旧订阅进程未退出，已停止重连，请手动检查 dws event status'
                        unclosed = True
                    if not unclosed:
                        if status_thread:
                            status_thread.join(timeout=2)
                        proc.stdout.close()
                        proc.stderr.close()
                if not unclosed:
                    self.process = None
            if (unclosed or not ready.is_set()) and not self.stop_event.is_set():
                self.state = 'error'
                return
            self.state = 'reconnecting'
            if self.stop_event.wait(delay):
                break
            delay = min(delay*2, 60)
        self.state = 'stopped'

    def stop(self):
        self.stop_event.set()
        proc = self.process
        if proc and proc.poll() is None:
            proc.terminate()
        if self.thread:
            self.thread.join(timeout=12)

    def status(self):
        return dict(name=self.name, state=self.state, error=self.error,
                    received=self.received, last_event_at=self.last_event_at)


def own_open_id(profile, user_id):
    result = subprocess.run(prefix(profile)+['contact','user','get-self','--format','json'],
                            capture_output=True,text=True,timeout=20)
    if result.returncode:
        raise ValueError('无法核对本人身份，暂停回复学习')
    data = json.loads(result.stdout)
    people = data.get('result', [])
    matches = [p.get('orgEmployeeModel', {}) for p in people if isinstance(p, dict)] if isinstance(people, list) else []
    matches = [p for p in matches if p.get('userId') == user_id and p.get('openDingTalkId')]
    if data.get('success') is not True or len(matches) != 1:
        raise ValueError('本人身份不唯一，暂停回复学习')
    return matches[0]['openDingTalkId']


def recent_reply_messages(task):
    flag = '--group' if task['kind'] == 'group' else '--open-dingtalk-id'
    result = subprocess.run(prefix(task['profile'])+['chat','+chat-messages',flag,task['target'],
                            '--limit','30','--no-reactions','--format','json'],
                            capture_output=True,text=True,timeout=20)
    if result.returncode:
        raise ValueError('部分会话无法读取回复记录（可能缺少跨组织权限），已跳过')
    data = json.loads(result.stdout)
    if not isinstance(data.get('messages'), list) or data.get('failedCount') or data.get('failures'):
        raise ValueError('回复记录读取不完整，已跳过')
    return data['messages']
