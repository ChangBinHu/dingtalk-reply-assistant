import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from assistant_app.auth import DwsAuth, auth_error
from assistant_app.runtime import dws_command, prepare_dws


class AuthTests(unittest.TestCase):
    def test_bundled_tool_uses_writable_versioned_cache_not_sealed_app(self):
        with tempfile.TemporaryDirectory() as root:
            binary=Path(root)/'Resources/backend/DingCodeBackend'
            tool=Path(root)/'Resources/tools/dws';tool.parent.mkdir(parents=True)
            state=Path(root)/'state'
            with patch('assistant_app.runtime.sys.frozen',True,create=True),patch('assistant_app.runtime.sys.executable',str(binary)),patch('assistant_app.runtime._prepared_dws',None):
                with self.assertRaises(RuntimeError):dws_command()
                with self.assertRaises(FileNotFoundError):prepare_dws(state)
                tool.write_bytes(b'binary');tool.chmod(0o755)
                prepare_dws(state);resolved=Path(dws_command())
                self.assertTrue(resolved.is_relative_to(state))
                self.assertEqual(resolved.read_bytes(),tool.read_bytes())
                resolved.write_bytes(b'changed')
                prepare_dws(state)
                self.assertEqual(resolved.read_bytes(),b'binary')
                self.assertEqual(list(tool.parent.iterdir()),[tool])

    def test_corrupt_download_is_rejected_before_extracting(self):
        from scripts import bundle_dws
        with tempfile.TemporaryDirectory() as root:
            cache=Path(root)/'.build/dws-1.0.71/dws-darwin-arm64.tar.gz'
            cache.parent.mkdir(parents=True);cache.write_bytes(b'corrupt')
            with patch.object(bundle_dws,'ROOT',Path(root)):
                with self.assertRaisesRegex(ValueError,'SHA256'):
                    bundle_dws.bundle(Path(root)/'resources','arm64')
            self.assertFalse((Path(root)/'resources').exists())

    def test_real_subprocess_failure_then_retry_without_browser_or_account(self):
        import sys
        with tempfile.TemporaryDirectory() as root:
            tool=Path(root)/'dws'
            tool.write_text('#!'+sys.executable+'\n'+"""import json, pathlib, sys
marker=pathlib.Path(__file__).with_name('attempt')
if 'login' in sys.argv:
    if not marker.exists():
        marker.write_text('retry')
        print('connection refused; token=PRIVATE',file=sys.stderr)
        sys.exit(1)
else:
    print(json.dumps(dict(authenticated=True,corp_id='test-corp',user_id='test-user',user_name='测试账号')))
""")
            tool.chmod(0o755)
            auth=DwsAuth()
            with patch('assistant_app.dingtalk.dws_command',return_value=str(tool)):
                auth.start('login','');auth.thread.join(5)
                self.assertEqual(auth.status()['status'],'network')
                self.assertNotIn('PRIVATE',str(auth.status()))
                auth.start('login','');auth.thread.join(5)
                self.assertEqual(auth.status()['status'],'authenticated')
                self.assertEqual(auth.status()['account']['user_id'],'test-user')
            auth.close()

    def test_cancel_rejects_late_success_and_allows_retry(self):
        import threading
        entered=threading.Event();release=threading.Event();callback=Mock()
        def delayed_identity(profile):
            entered.set();release.wait(4)
            return {'corp_id':'corp','user_id':'user'}
        auth=DwsAuth(callback)
        with patch('assistant_app.auth.identity',side_effect=delayed_identity):
            auth.start('check','');self.assertTrue(entered.wait(1))
            self.assertEqual(auth.cancel()['status'],'cancelled')
            release.set();auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'cancelled')
            callback.assert_not_called()
        with patch('assistant_app.auth.identity',return_value={'corp_id':'corp','user_id':'user'}):
            auth.start('check','');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'authenticated')
            callback.assert_called_once()

    def test_failure_messages_never_echo_credentials(self):
        for raw,expected in [('permission denied token=SECRET','permission'),('access_denied SECRET','cancelled'),('connection refused SECRET','network'),('unknown SECRET','failed')]:
            result=auth_error(raw)
            self.assertEqual(result['status'],expected)
            self.assertNotIn('SECRET',str(result))

    def test_failed_login_can_retry_and_success_requires_identity(self):
        auth=DwsAuth()
        failed=Mock();failed.communicate.return_value=('','access_denied secret');failed.returncode=1
        good=Mock();good.communicate.return_value=('','');good.returncode=0
        with patch('assistant_app.auth.subprocess.Popen',side_effect=[failed,good]),patch('assistant_app.auth.identity',return_value={'corp_id':'corp','user_id':'user','user_name':'我'}):
            auth.start('login','');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'cancelled')
            auth.start('login','');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'authenticated')

    def test_timeout_and_unknown_identity_are_not_success(self):
        auth=DwsAuth();process=Mock();process.communicate.side_effect=[subprocess.TimeoutExpired('dws',180),('','')]
        with patch('assistant_app.auth.subprocess.Popen',return_value=process):
            auth.start('login','');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'timeout')
            process.kill.assert_called_once()
        with patch('assistant_app.auth.identity',return_value={'corp_id':'corp'}):
            auth.start('check','');auth.thread.join(2)
            self.assertNotEqual(auth.status()['status'],'authenticated')

    def test_duplicate_login_rejected_and_check_does_not_launch_browser(self):
        auth=DwsAuth()
        with patch('assistant_app.auth.threading.Thread') as thread:
            auth.start('login','')
            with self.assertRaises(ValueError):auth.start('login','')
        auth=DwsAuth()
        with patch('assistant_app.auth.subprocess.Popen') as process,patch('assistant_app.auth.identity',return_value={'corp_id':'corp','user_id':'user'}):
            auth.start('check','');auth.thread.join(2)
            process.assert_not_called()
            self.assertEqual(auth.status()['status'],'authenticated')
