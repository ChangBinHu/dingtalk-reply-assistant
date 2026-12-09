"""User-initiated OAuth only; never expose CLI output or credentials to the page."""
import subprocess
import threading
from .dingtalk import identity, prefix


def auth_error(output):
    text=output.casefold()
    if any(x in text for x in ('access_denied', 'cancelled', 'canceled', '用户取消')):
        code,message='cancelled','授权已取消。点击重新登录，在官方页面完成授权。'
    elif any(x in text for x in ('permission', 'forbidden', 'scope', '权限', '管理员', '403')):
        code,message='permission','权限不足或需要管理员批准。请在钉钉确认所需权限后重新登录；重新安装无法解决权限限制。'
    elif any(x in text for x in ('timeout', 'timed out', '超时')):
        code,message='timeout','授权超时。请重新登录，并在三分钟内完成官方页面授权。'
    elif any(x in text for x in ('network', 'connection', 'dial tcp', 'resolve', '网络', 'tls')):
        code,message='network','暂时无法连接钉钉。请检查网络或代理后重试。'
    else:
        code,message='failed','登录未完成或登录状态已失效。请重新登录；如仍失败，请检查网络及钉钉组织授权。'
    return dict(status=code,message=message,account={})


class DwsAuth:
    def __init__(self, on_success=None):
        self.lock=threading.Lock()
        self.value=dict(status='unchecked',message='尚未检查登录状态。可以检查已有登录，或登录钉钉。',account={})
        self.process=None
        self.thread=None
        self.closed=False
        self.cancel_requested=False
        self.on_success=on_success or (lambda:None)

    def status(self):
        with self.lock:
            return dict(self.value,account=dict(self.value['account']),busy=bool(self.thread and self.thread.is_alive()))

    def start(self, action, profile):
        if action not in ('login','check'):
            raise ValueError('未知登录操作')
        with self.lock:
            if self.closed or self.value['status']=='pending' or (self.thread and self.thread.is_alive()):
                raise ValueError('正在处理登录，请等待当前授权结束后再试')
            self.cancel_requested=False
            self.value=dict(status='pending',message='请在浏览器打开的钉钉官方页面完成授权（最长三分钟）。' if action=='login' else '正在检查已有登录状态…',account={})
            self.thread=threading.Thread(target=self._run,args=(action,profile),daemon=True,name='dws-auth')
            self.thread.start()
        return self.status()

    def _run(self, action, profile):
        try:
            if action=='login':
                with self.lock:
                    if self.closed or self.cancel_requested:return
                    self.process=subprocess.Popen(prefix(profile)+['auth','login'],stdin=subprocess.DEVNULL,
                                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                    process=self.process
                try:
                    stdout,stderr=process.communicate(timeout=180)
                except subprocess.TimeoutExpired:
                    process.kill();process.communicate()
                    raise
                if process.returncode:
                    result=auth_error(stdout+'\n'+stderr)
                    self._finish(result);return
            if self.closed or self.cancel_requested:return
            account=identity(profile)
            if not account.get('corp_id') or not account.get('user_id'):
                raise ValueError('身份尚未核验')
            accepted=self._finish(dict(status='authenticated',message='账号已核验。消息监听是否可用，请查看下方连接状态；权限不足需单独授权。',account=account))
            if accepted and not self.closed:self.on_success()
        except subprocess.TimeoutExpired:
            self._finish(auth_error('timeout'))
        except FileNotFoundError:
            self._finish(dict(status='missing',message='找不到 DWS。安装包可能不完整，请重新下载安装；源码运行请安装 DWS。',account={}))
        except Exception as exc:
            self._finish(auth_error(str(exc)))
        finally:
            with self.lock:self.process=None

    def _finish(self, value):
        with self.lock:
            if not self.closed and not self.cancel_requested:
                self.value=value
                return True
            return False

    def cancel(self):
        with self.lock:
            if self.value['status']=='pending':
                self.cancel_requested=True
                self.value=dict(status='cancelled',message='本次登录已取消，已有凭据未删除。请关闭旧授权页，再点击重新登录。',account={})
                if self.process is not None and self.process.poll() is None:
                    try:self.process.kill()
                    except ProcessLookupError:pass
        if self.thread and self.thread.is_alive():self.thread.join(2)
        return self.status()

    def close(self):
        with self.lock:
            self.closed=True
            if self.process is not None and self.process.poll() is None:
                self.process.kill()
        if self.thread and self.thread.is_alive():self.thread.join(2)
