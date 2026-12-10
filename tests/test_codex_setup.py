import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class CodexSetupTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.auth_root=temporary.name

    def test_git_optional(self):
        from assistant_app.setup import setup_status
        with patch('assistant_app.setup.shutil.which', side_effect=lambda name: None if name=='git' else '/tools/'+name):
            self.assertTrue(setup_status()['dependencies_ready'])

    def test_no_git_keeps_local_snapshot_unknown(self):
        from assistant_app.analysis import snapshot
        with tempfile.TemporaryDirectory() as root, patch('assistant_app.analysis.subprocess.run', side_effect=FileNotFoundError):
            result=snapshot(root)
        self.assertIsNone(result['dirty'])
        self.assertFalse(result['git_available'])

    def test_failed_git_is_not_clean(self):
        from assistant_app.analysis import snapshot
        with patch('assistant_app.analysis.subprocess.run', return_value=subprocess.CompletedProcess([],128,'','')):
            self.assertIsNone(snapshot('/tmp')['dirty'])

    def test_packaged_codex_has_absolute_path(self):
        from assistant_app.runtime import codex_command
        with patch('assistant_app.runtime.sys.frozen', True, create=True), patch('assistant_app.runtime.sys.executable','/App/Contents/Resources/backend/Backend'):
            self.assertEqual(codex_command(),'/App/Contents/Resources/tools/codex')

    def test_login_failure_can_retry_and_check(self):
        from assistant_app.codex_auth import CodexAuth
        auth=CodexAuth(self.auth_root)
        try:
            with patch.object(auth, '_command', return_value=(1,'network secret-token')):
                auth.start('login');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'network')
            self.assertNotIn('secret-token',str(auth.status()))
            with patch.object(auth, '_command', return_value=(0,'')), patch.object(auth,'_activate',return_value=True):
                auth.start('login');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'authenticated')
        finally:auth.close()

    def test_status_does_not_start_login(self):
        from assistant_app.codex_auth import CodexAuth
        auth=CodexAuth(self.auth_root)
        with patch.object(auth,'_command',return_value=(1,'Not logged in')) as command:
            auth.start('check');auth.thread.join(10)
        self.assertEqual(command.call_args.args[0],['login','status'])
        self.assertEqual(auth.status()['status'],'unauthenticated')
        auth.close()

    def test_real_cancel_and_retry_without_touching_credentials(self):
        import os
        import time
        from assistant_app.codex_auth import CodexAuth
        with tempfile.TemporaryDirectory() as root:
            cli=Path(root)/'codex'
            cli.write_text('#!/bin/sh\nif [ "$2" = "status" ]; then exit 0; fi\nexec /bin/sleep 30\n')
            cli.chmod(0o755)
            auth=CodexAuth(self.auth_root)
            try:
                with patch('assistant_app.codex_auth.codex_command',return_value=str(cli)):
                    auth.start('login')
                    for _ in range(100):
                        if auth.process is not None:break
                        time.sleep(.01)
                    self.assertIsNotNone(auth.process)
                    pid=auth.process.pid
                    self.assertEqual(auth.cancel()['status'],'cancelled')
                    self.assertFalse(auth.status()['busy'])
                    with self.assertRaises(ProcessLookupError):os.kill(pid,0)
                    auth.start('check');auth.thread.join(10)
                    self.assertEqual(auth.status()['status'],'authenticated')
            finally:auth.close()

    def test_login_uses_empty_home_and_only_success_switches_account(self):
        from assistant_app.codex_auth import CodexAuth
        from assistant_app.runtime import configure_codex, codex_environment
        with tempfile.TemporaryDirectory() as root:
            configure_codex(root)
            auth=CodexAuth(root)
            seen=[]
            def command(args,timeout,env=None):
                seen.append(env['CODEX_HOME'])
                attempt=Path(env['CODEX_HOME'])
                if args[-1]=='login':
                    self.assertFalse((attempt/'auth.json').exists())
                    (attempt/'auth.json').write_text('{"test_fixture":true}')
                return 0,''
            with patch.object(auth,'_command',side_effect=command):
                auth.start('login');auth.thread.join(2)
            self.assertEqual(auth.status()['status'],'authenticated')
            active=codex_environment()['CODEX_HOME']
            self.assertNotEqual(active,seen[0])
            self.assertFalse(Path(seen[0]).exists())
            with patch.object(auth,'_command',return_value=(1,'access_denied')):
                auth.start('login');auth.thread.join(2)
            self.assertEqual(codex_environment()['CODEX_HOME'],active)
            self.assertTrue((Path(active)/'auth.json').exists())
            self.assertEqual((Path(active)/'auth.json').stat().st_mode&0o777,0o600)
            auth.close()
        from assistant_app import runtime
        runtime._codex_state=None

    def test_service_start_checks_codex_without_starting_authorization(self):
        from assistant_app.service import Service
        service=Service(Path(self.auth_root))
        with patch.object(service.codex_auth,'start') as codex, patch.object(service.auth,'start') as dws:
            try:
                service.start(listen=False)
                codex.assert_called_once_with('check')
                dws.assert_not_called()
            finally:service.stop()
