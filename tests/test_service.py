import tempfile
import unittest
from pathlib import Path

from assistant_app.analysis import Analyzer
from assistant_app.service import Service


class FakeModel:
    def __init__(self, route):
        self.route = route

    def complete(self, prompt, schema):
        if 'project_id' in schema['properties']:
            return self.route
        return dict(summary='找到版本限制', analysis='本地存在版本判断，需核实实际版本。',
                    uncertainties=['需要客户端版本'], reply='请提供客户端版本，我确认一下适用条件。',
                    evidence=[dict(path='../../secret.go', line=1, reason='伪造证据')])


class AnalyzerTests(unittest.TestCase):
    def test_ambiguous_routing_produces_clarification_without_code(self):
        task = dict(project_id='', text='帮我看看异常')
        config = dict(projects=[dict(id='a', name='项目甲', description='聊天', keywords=['聊天'], path='/tmp')])
        result = Analyzer(FakeModel(dict(project_id='', confidence=.1, keywords=[]))).analyze(task, config, [])
        self.assertIsNotNone(result)
        self.assertEqual(result[0], "")
        self.assertTrue(result[1]["reply"])
        self.assertEqual(result[1]["evidence"], [])
        self.assertEqual(result[2]["basis"], "未选择项目，未检索代码")

    def test_citations_outside_evidence_are_removed(self):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, 'chat.go').write_text('package chat\n// story visible\n')
            project = dict(id='crushie', name='Crushie', description='聊天', keywords=['故事'], path=temp)
            result = Analyzer(FakeModel(dict(project_id='crushie', confidence=1, keywords=['story']))).analyze(
                dict(project_id='', text='Crushie 故事'), dict(projects=[project]), [])
            self.assertEqual(result[0], 'crushie')
            self.assertEqual(result[1]['evidence'], [])
            self.assertTrue(any('已移除' in s for s in result[1]['uncertainties']))


class ServiceTests(unittest.TestCase):
    def test_startup_identity_failure_automatically_retries(self):
        import time
        from unittest.mock import patch
        class FakeListener:
            thread=None
            state='listening'
            def __init__(self, *args): pass
            def start(self): pass
            def stop(self): pass
        with tempfile.TemporaryDirectory() as temp:
            service=Service(Path(temp))
            with patch('assistant_app.service.identity', side_effect=[RuntimeError('temporary offline'), {'corp_id':'test'}]) as check, patch('assistant_app.service.Listener', FakeListener):
                service.start()
                try:
                    deadline=time.monotonic()+4
                    while time.monotonic()<deadline and not service.listeners:
                        time.sleep(.02)
                    self.assertEqual(check.call_count, 2)
                    self.assertEqual(len(service.listeners), 2)
                    self.assertEqual(service.connection_error, '')
                finally:
                    service.stop()

    def test_manual_reconnect_after_failed_subscription(self):
        from unittest.mock import patch
        from assistant_app.dingtalk import Listener
        import sys
        with tempfile.TemporaryDirectory() as temp:
            service = Service(Path(temp))
            failed = Listener('failed', [sys.executable, '-c', 'raise SystemExit(5)'], lambda _: None)
            failed.start()
            failed.thread.join(3)
            service.listeners = [failed]
            service.listen_enabled = True
            with patch('assistant_app.service.identity', return_value={'corp_id': 'test'}) as check, patch('assistant_app.service.consume_specs', return_value=[]):
                service.restart_listeners()
                service.manager.join(3)
                self.assertEqual(check.call_count, 1)
                self.assertEqual(service.connection_error, '')
            service.stop()

    def test_stop_cancels_inflight_analysis(self):
        import threading
        class SlowAnalysis:
            def __init__(self):
                self.started=threading.Event()
                self.cancelled=threading.Event()
            def analyze(self, *_):
                self.started.set()
                self.cancelled.wait(3)
                return None
            def cancel(self):
                self.cancelled.set()
        with tempfile.TemporaryDirectory() as temp:
            analyzer=SlowAnalysis()
            service=Service(Path(temp), analyzer=analyzer)
            service.start(listen=False)
            service.sample('Crushie 测试问题')
            self.assertTrue(analyzer.started.wait(2))
            service.stop()
            self.assertTrue(analyzer.cancelled.is_set())
            service.worker.join(3)

    def test_worker_creates_review_without_ever_sending(self):
        import time
        class Analysis:
            def analyze(self, *_):
                return 'crushie', dict(summary='结果', reply='待审核文字'), {}
        with tempfile.TemporaryDirectory() as temp:
            sent=[]
            service=Service(Path(temp), sender=lambda task: sent.append(task), analyzer=Analysis())
            service.config.save(dict(service.config.get(), notifications=False))
            service.start(listen=False)
            try:
                task=service.sample('Crushie 测试问题')
                deadline=time.monotonic()+3
                while time.monotonic()<deadline and service.store.get(task['id'])['status']!='review':
                    time.sleep(.02)
                self.assertEqual(service.store.get(task['id'])['status'], 'review')
                self.assertEqual(sent, [])
            finally:
                service.stop()
                service.worker.join(3)


if __name__ == '__main__':
    unittest.main()
