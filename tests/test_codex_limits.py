import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from assistant_app.analysis import Codex, codex_failure, TransientCodexError


class LimitTests(unittest.TestCase):
    def test_specific_errors(self):
        for msg in ('failed at line 429', 'rate limits unavailable', 'trace 429 abc', '429 insufficient_quota'):
            self.assertNotIsInstance(codex_failure(msg), TransientCodexError)
        for msg in ('HTTP 429', 'unexpected status 429 Too Many Requests', 'rate_limit_exceeded', {'status':429}):
            err = codex_failure(msg)
            self.assertIsInstance(err, TransientCodexError)
            self.assertIn('限流', str(err))
        self.assertNotIn('secret', str(codex_failure('HTTP 429 token=secret')))

    def simulate(self, model, errors):
        commands = []
        def spawn(args, **kw):
            commands.append(args)
            proc = Mock(stdout=None)
            msg = errors.pop(0) if errors else ''
            proc.returncode = int(bool(msg))
            if not msg:
                Path(args[args.index('--output-last-message')+1]).write_text('{"ok":true}')
            proc.communicate.return_value = (None, msg)
            return proc
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CODEX_HOME=tmp), patch('assistant_app.analysis.subprocess.Popen',spawn):
            Path(tmp,'config.toml').write_text('model="desktop"\nservice_tier="priority"\n')
            self.assertTrue(model.complete('test',{})['ok'])
        return commands

    def test_fallback(self):
        first,second=self.simulate(Codex(),['model desktop is not supported'])
        self.assertIn('desktop',first)
        self.assertIn('service_tier="priority"',first)
        self.assertIn('--ignore-user-config',first)
        self.assertNotIn('--model',second)
        self.assertFalse(any(x.startswith('service_tier=') for x in second))
        first,second=self.simulate(Codex('explicit'),['unsupported service_tier'])
        self.assertIn('explicit',second)

    def test_backoff_and_tool_guard(self):
        m=Codex()
        m.cancelled.wait=Mock(return_value=False)
        commands=self.simulate(m,['HTTP 429']*3)
        self.assertEqual(len(commands),4)
        self.assertEqual([c.args[0] for c in m.cancelled.wait.call_args_list],[30,60,120])
        m.tool_started.set()
        with self.assertRaisesRegex(RuntimeError,'限流'):
            self.simulate(m,['HTTP 429'])
        self.assertEqual(m.cancelled.wait.call_count,3)

    def test_skip_rejected_combination_until_expiry(self):
        with patch('assistant_app.analysis.time.monotonic',return_value=100) as clock:
            self.simulate(Codex('test-expiry'),['invalid service_tier'])
            self.assertNotIn('service_tier="priority"',self.simulate(Codex('test-expiry'),[])[0])
            clock.return_value += 901
            self.assertIn('service_tier="priority"',self.simulate(Codex('test-expiry'),[])[0])

    def test_quota_and_retry_budget(self):
        m=Codex()
        m.cancelled.wait=Mock(return_value=False)
        with self.assertRaisesRegex(RuntimeError,'额度'):
            self.simulate(m,['HTTP 429 exceeded your current quota'])
        m.cancelled.wait.assert_not_called()
        with self.assertRaisesRegex(RuntimeError,'已自动重试 3 次'):
            self.simulate(m,['HTTP 429']*4)
        self.assertEqual(m.cancelled.wait.call_count,3)
