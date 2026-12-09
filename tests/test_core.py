import tempfile
import unittest
from pathlib import Path

from assistant_app.store import Store, Conflict
from assistant_app.config import validate_config


def message(key='m1', **kwargs):
    return dict(key=key, kind='group', target='cid-test', sender='测试同事',
                text='Crushie 聊天列表为什么没有故事？', source='live', **kwargs)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'test.db')

    def tearDown(self):
        self.tmp.cleanup()

    def draft(self, source='live'):
        msg = message()
        msg['source'] = source
        task = self.store.ingest(msg)
        self.store.start_analysis(task['id'], 'crushie')
        return self.store.finish_analysis(task['id'], {'reply': '请检查客户端版本。', 'summary': '版本限制'}, {})

    def test_duplicate_events_are_one_task(self):
        first = self.store.ingest(message())
        second = self.store.ingest(message())
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(len(self.store.list()), 1)

    def test_pending_tasks_remain_visible_after_200_newer_closed_tasks(self):
        draft=self.draft()
        for i in range(200):
            task=self.store.ingest(message(key=f'new-{i}'))
            self.store.dismiss(task['id'], task['version'])
        self.assertIn(draft['id'], {t['id'] for t in self.store.list()})

    def test_approval_requires_current_reviewed_draft(self):
        draft = self.draft()
        with self.assertRaises(Conflict):
            self.store.claim_send(draft['id'], draft['version'], False)
        edited = self.store.edit_draft(draft['id'], draft['version'], '请提供客户端版本。')
        with self.assertRaises(Conflict):
            self.store.claim_send(draft['id'], draft['version'], True)
        claim = self.store.claim_send(edited['id'], edited['version'], True)
        self.assertEqual(claim['draft'], '请提供客户端版本。')
        self.assertEqual(claim['target'], 'cid-test')
        with self.assertRaises(Conflict):
            self.store.claim_send(edited['id'], edited['version'], True)

    def test_sample_messages_cannot_be_sent(self):
        draft = self.draft(source='sample')
        with self.assertRaises(Conflict):
            self.store.claim_send(draft['id'], draft['version'], True)

    def test_recovery_never_resends_uncertain_messages(self):
        draft = self.draft()
        self.store.claim_send(draft['id'], draft['version'], True)
        self.store.recover()
        self.assertEqual(self.store.get(draft['id'])['status'], 'send_unknown')
        with self.assertRaises(Conflict):
            self.store.claim_send(draft['id'], draft['version'], True)

    def test_dismissed_tasks_cannot_be_finished_by_late_analysis(self):
        task = self.store.ingest(message())
        self.store.start_analysis(task['id'], 'crushie')
        task = self.store.get(task['id'])
        self.store.dismiss(task['id'], task['version'])
        with self.assertRaises(Conflict):
            self.store.finish_analysis(task['id'], {'reply': '迟到草稿'}, {})

    def test_claim_is_atomic_across_connections(self):
        import concurrent.futures
        draft = self.draft()
        def claim():
            try:
                self.store.claim_send(draft['id'], draft['version'], True)
                return True
            except Conflict:
                return False
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(lambda _: claim(), range(2))), 1)


class ConfigTests(unittest.TestCase):
    def test_private_modes_accept_all_contacts_and_off_but_not_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            project=dict(id='x',name='项目',path=root,description='',keywords=[])
            for mode in ('all','contacts','off'):
                self.assertEqual(validate_config(dict(projects=[project],contacts=[],private_mode=mode))['private_mode'],mode)
            with self.assertRaises(ValueError):
                validate_config(dict(projects=[project],contacts=[],private_mode='unknown'))

    def test_paths_must_exist_and_project_ids_are_unique(self):
        with tempfile.TemporaryDirectory() as root:
            project = dict(id='x', name='项目', path=root, description='', keywords=[])
            config = dict(projects=[project, project], contacts=[], private_mode='contacts')
            with self.assertRaises(ValueError):
                validate_config(config)


if __name__ == '__main__':
    unittest.main()
