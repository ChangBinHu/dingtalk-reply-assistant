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

    def test_pending_action_allows_analysis_but_defers_knowledge(self):
        store = self.service.store
        task = self.add('first', 'a')
        store.start_analysis(task['id'], '')
        store.finish_analysis(task['id'], dict(action_plan=dict(goal='check')),
                              dict(incoming_sender='a', rule_decision=dict(auto_pending=True)))
        self.assertTrue(store.reply_work_pending())
        self.assertIsNone(store.next_auto_action({store.sender_key(task)}))
        second = self.add('second', 'a')
        self.assertEqual(store.next_queued()['id'], second['id'])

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

    def test_parallel_same_chat_no_duplicate_during_planning(self):
        s = self.service
        tasks = [self.add('msg'+str(i), 'a') for i in range(4)]
        gate = threading.Event()
        self.addCleanup(gate.set)
        s.rule_planner = lambda *a, **k: (gate.wait(4), dict(mode='manual', revision='', rule_ids=[]))[1]
        s.analyzer.analyze.return_value = '', dict(reply='draft'), {}
        try:
            for _ in range(3):
                self.assertTrue(s.dispatch_analysis())
            self.assertFalse(s.dispatch_analysis())
            self.assertEqual(set(s.analysis_jobs), {t['id'] for t in tasks[:3]})
        finally:
            jobs=list(s.analysis_jobs.values())
            gate.set()
            for _,thread in jobs:thread.join(3)
        self.assertEqual(s.analyzer.analyze.call_count,3)

    def test_younger_action_waits_for_older_analysis(self):
        store=self.service.store
        first=self.add('first','a')
        second=self.add('second','a')
        store.start_analysis(first['id'],'')
        store.start_analysis(second['id'],'')
        store.finish_analysis(second['id'],dict(action_plan=dict(goal='check')),
                              dict(incoming_sender='a',rule_decision=dict(auto_pending=True)))
        self.assertIsNone(store.next_auto_action())
        store.finish_analysis(first['id'],dict(reply='draft'),{})
        self.assertEqual(store.next_auto_action()['id'],second['id'])

    def test_group_approval_has_reserved_capacity_even_when_sender_is_busy(self):
        from tests.test_action_rules import message, rule
        from tests.test_op_approval import URL, op
        from assistant_app.service import MAX_ACTIONS
        s = self.service
        r = rule(op_account='test',op_group_mentions=True,op_reply=True,op_link_only=True,
                 kind='all',target='',capability='auto',project_id='',keywords=['op.yukework.com'])
        s.config.save(dict(s.config.get(),listen_at=True,browser_pages=['*'],action_rules=[r]))
        rules = s.config.get()['action_rules']
        inbound = dict(incoming_sender='peer',direct_mention=True,incoming_revision=op.fingerprint(rules))
        msg = message(kind='group', target='group')
        prior = s.store.ingest(msg,inbound=inbound)
        order = s.store.ingest(dict(msg,key='order',text='@同事 '+URL),inbound=inbound)
        key = s.store.sender_key(prior)
        s.account_cache.get = Mock(return_value=dict(corp_id='corp',user_id='me'))
        s.busy_senders.add(key)
        # Saturate both normal pools. No real browser or sender.
        s.analysis_jobs.update({str(i):(Mock(),threading.Thread()) for i in range(MAX_CODEX_CALLS)})
        s.action_jobs.update({str(i):(Mock(),threading.Thread()) for i in range(MAX_ACTIONS)})
        entered, release = threading.Event(), threading.Event()
        def process(*args):
            entered.set()
            release.wait(3)
            return dict(blocked=True,summary='test only',reply='')
        with patch.object(op,'process',side_effect=process) as run:
            try:
                self.assertTrue(s.dispatch_analysis())
                with s.action_lock:
                    job=s.analysis_jobs.get(order['id'])
                if job: job[1].join(2)
                self.assertEqual(s.store.get(order['id'])['status'],'action_ready')
                s.dispatch_auto_action()
                self.assertTrue(entered.wait(1))
                thread=s.action_jobs[order['id']][1]
                s.dispatch_auto_action()
                run.assert_called_once()
                self.assertEqual(s.store.get(prior['id'])['status'],'queued')
                s.sender.assert_not_called()
            finally:
                release.set()
                for jobs in (s.analysis_jobs,s.action_jobs):
                    for i in range(MAX_CODEX_CALLS):jobs.pop(str(i),None)
            thread.join(2)
        self.assertIsNone(s.approval_job)
        self.assertIn(key,s.busy_senders)
