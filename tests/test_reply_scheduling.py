import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from assistant_app.analysis import Codex, MAX_CODEX_CALLS
from assistant_app.service import Service


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.service = Service(Path(tmp.name), sender=Mock(), analyzer=Mock())
        self.addCleanup(self.service.stop)

    def add(self, name, sender, target='group'):
        return self.service.store.ingest(dict(key=name, kind='group', target=target,
            sender='同名', text=name, source='live', profile='p'), inbound=dict(incoming_sender=sender))

    def test_sender_fifo_across_conversations_without_head_of_line_blocking(self):
        s = self.service
        first = self.add('first', 'a')
        second = self.add('second', 'a', 'another')
        other = self.add('other', 'b')
        release = threading.Event()
        self.addCleanup(release.set)
        started = []
        def analyze(task, *_):
            started.append(task['text'])
            if task['id'] == first['id']:
                release.wait(5)
            return '', dict(reply='draft'), {}
        s.analyzer.analyze.side_effect = analyze
        s.rule_planner = lambda *a, **kw: dict(mode='manual', revision='', rule_ids=[])
        self.assertTrue(s.dispatch_analysis())
        first_thread = s.analysis_jobs[first['id']][1]
        self.assertTrue(s.dispatch_analysis())
        with s.action_lock:
            job = s.analysis_jobs.get(other['id'])
        if job:
            job[1].join(3)
        self.assertEqual(s.store.get(other['id'])['status'], 'review')
        self.assertEqual(s.store.get(second['id'])['status'], 'queued')
        self.assertFalse(s.dispatch_analysis())
        release.set()
        first_thread.join(3)
        self.assertTrue(s.dispatch_analysis())
        with s.action_lock:
            job = s.analysis_jobs.get(second['id'])
        if job:
            job[1].join(3)
        self.assertEqual(started[-1], 'second')
        self.assertEqual(s.store.get(second['id'])['status'], 'review')
        s.sender.assert_not_called()

    def test_pending_action_reserves_sender_and_defers_knowledge(self):
        store = self.service.store
        task = self.add('first', 'a')
        store.start_analysis(task['id'], '')
        store.finish_analysis(task['id'], dict(action_plan=dict(goal='check')),
                              dict(incoming_sender='a', rule_decision=dict(auto_pending=True)))
        self.assertTrue(store.reply_work_pending())
        self.assertIsNone(store.next_auto_action({store.sender_key(task)}))
        self.add('second', 'a')
        other = self.add('other', 'b')
        self.assertEqual(store.next_queued()['id'], other['id'])

    def test_global_limit_and_cancel_while_waiting(self):
        gate = threading.Event()
        full = threading.Barrier(MAX_CODEX_CALLS+1)
        def run(*args):
            full.wait(3)
            gate.wait(5)
        with patch.object(Codex, '_complete', side_effect=run) as call, ThreadPoolExecutor(MAX_CODEX_CALLS+1) as pool:
            try:
                jobs = [pool.submit(Codex().complete, '', {}) for _ in range(MAX_CODEX_CALLS)]
                full.wait(3)
                extra = Codex()
                queued = pool.submit(extra.complete, '', {})
                extra.cancel()
                with self.assertRaisesRegex(RuntimeError, '取消'):
                    queued.result(1)
                self.assertEqual(call.call_count, MAX_CODEX_CALLS)
            finally:
                gate.set()
            for job in jobs:
                job.result(2)
