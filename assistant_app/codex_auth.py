"""Explicit official Codex browser login, using the same credentials as analysis.

No CLI output, URLs, keys or tokens are returned to the management page.
Cancelling only terminates this attempt; it never logs out an existing account.
"""
import os
import signal
import subprocess
import threading
import tempfile
import shutil
import uuid
from pathlib import Path
from .runtime import codex_command, codex_environment


class CodexAuth:
    def __init__(self, state_dir=None):
        self.directory=Path(state_dir or Path.home()/"Library/Application Support/DingCodeAssistant")/"codex-auth"
        self.lock=threading.Lock()
        self.value=dict(status='unchecked', message='尚未检查 Codex 登录。可使用已有登录，或打开官方页面登录。')
        self.action=None
        self.thread=None
        self.process=None
        self.closed=False
        self.cancel_requested=False

    def status(self):
        with self.lock:
            return dict(self.value, action=self.action, busy=bool(self.thread and self.thread.is_alive()))

    def start(self, action):
        if action not in ('login','check'):
            raise ValueError('未知 Codex 登录操作')
        with self.lock:
            if self.closed or (self.thread and self.thread.is_alive()):
                raise ValueError('当前登录尚未结束，请稍后重试')
            self.cancel_requested=False
            self.action=action
            self.value=dict(status='pending', message='请在打开的官方页面完成 Codex 登录（最长十分钟）；完成后自动检查。' if action=='login' else '正在检查 Codex 登录…')
            self.thread=threading.Thread(target=self._run,args=(action,),daemon=True,name='codex-auth')
            self.thread.start()
        return self.status()

    def _kill(self):
        if self.process is not None and self.process.poll() is None:
            try:os.killpg(self.process.pid,signal.SIGKILL)
            except ProcessLookupError:pass

    def _command(self, args, timeout, env=None):
        with self.lock:
            if self.closed or self.cancel_requested:
                return 1,''
            self.process=subprocess.Popen([codex_command(),*args],stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True,env=env or codex_environment())
            process=self.process
        try:
            out,err=process.communicate(timeout=timeout)
            return process.returncode,out+'\n'+err
        except subprocess.TimeoutExpired:
            with self.lock:self._kill()
            process.communicate(timeout=5)
            raise
        finally:
            with self.lock:self.process=None

    def _finish(self, status, message):
        with self.lock:
            if not self.closed and not self.cancel_requested:
                self.value=dict(status=status,message=message)

    def _error(self, text):
        text=text.casefold()
        if any(x in text for x in ('access_denied','cancelled','canceled')):
            self._finish('cancelled','登录已取消。关闭旧授权页后可重新登录。')
        elif any(x in text for x in ('network','connection','tls','resolve','dns')):
            self._finish('network','无法连接 Codex 登录服务，请检查网络或代理后重试。')
        elif any(x in text for x in ('address already in use','bind')):
            self._finish('failed','登录端口被占用，请关闭其他 Codex 登录流程后重试。')
        else:
            self._finish('failed','Codex 登录未完成，请重新登录；如仍失败，请检查网络和账号权限。')

    def _activate(self, attempt):
        # Serialize the credential switch with cancellation. A failed login never
        # touches either the user's ~/.codex or the previously selected account.
        with self.lock:
            if self.closed or self.cancel_requested:return False
            if not (attempt/'auth.json').is_file():
                raise ValueError('登录凭据未生成')
            name=str(uuid.uuid4())
            destination=self.directory/name
            destination.mkdir(mode=0o700)
            shutil.copyfile(attempt/'auth.json',destination/'auth.json')
            (destination/'auth.json').chmod(0o600)
            pointer=self.directory/(name+'.tmp')
            pointer.write_text(name)
            pointer.chmod(0o600)
            os.replace(pointer,self.directory/'current')
            return True

    def _run(self, action):
        try:
            if action=='login':
                self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
                with tempfile.TemporaryDirectory(prefix='attempt-',dir=self.directory) as temp:
                    env=dict(os.environ,CODEX_HOME=temp)
                    code,output=self._command(['-c','cli_auth_credentials_store="file"','login'],600,env)
                    if code:
                        self._error(output);return
                    code,_=self._command(['login','status'],20,env)
                    if code==0 and self._activate(Path(temp)):
                        self._finish('authenticated','已复用现有 Codex 登录，无需重复授权。模型使用额度取决于当前账号。')
                    elif code:
                        self._finish('unauthenticated','登录后校验未通过，原有凭据保留，请重试。')
            else:
                code,_=self._command(['login','status'],20)
                if code==0:
                    self._finish('authenticated','已复用现有 Codex 登录，无需重复授权。模型使用额度取决于当前账号。')
                else:
                    self._finish('unauthenticated','尚未登录 Codex，或登录状态不可用，请点击登录 / 重试。')
        except FileNotFoundError:
            self._finish('missing','找不到 Codex CLI，请重新下载安装包；源码运行需自行安装。')
        except subprocess.TimeoutExpired:
            self._finish('timeout','登录或检查超时，请关闭旧授权页后重试。')
        except Exception:
            self._finish('failed','无法完成 Codex 登录，请检查网络后重试。')

    def cancel(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                self.cancel_requested=True
                self.value=dict(status='cancelled',message='本次登录已取消，已有凭据未删除。关闭旧授权页后可重新登录。')
                self._kill()
        if self.thread and self.thread.is_alive():self.thread.join(2)
        return self.status()

    def close(self):
        with self.lock:
            self.closed=True
            self._kill()
        if self.thread and self.thread.is_alive():self.thread.join(2)
