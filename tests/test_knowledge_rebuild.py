import tempfile
import unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge
from assistant_app.knowledge_rebuild import STRATEGY_VERSION
from test_topic_knowledge import Model, group

class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'kb.db';self.kb=ChatKnowledge(self.path)
        self.model=Model(lambda d:dict(groups=[group([m['key'] for m in d['messages']],title='退款规则',conclusion='需要订单号和支付凭证')],ignored=[]))
    def tearDown(self):self.tmp.cleanup()
    def add(self,key,profile='p'):
        self.kb.ingest(dict(profile=profile,target='c',kind='private',sender='测试',key=key,text='退款规则：需要订单号和支付凭证。'+key,timestamp='2026-12-10 10:00:00'))
    def finish(self):
        for _ in range(20):
            self.kb.rebuild.step('p',self.model,batch=1)
            if self.kb.rebuild.job('p')['status']=='complete':return
        self.fail(self.kb.rebuild.status('p'))
    def test_atomic_rebuild_and_incremental(self):
        self.add('a');self.kb.topics.update('p',self.model)
        old=self.kb.topics.list('p')[0]['id'];self.kb.rebuild.start('p')
        self.kb.rebuild.step('p',self.model,batch=1)
        self.assertEqual(self.kb.topics.list('p')[0]['id'],old)
        self.add('b');self.finish()
        rows=self.kb.topics.list('p');self.assertEqual({s['key'] for r in rows for s in r['sources']},{'a','b'})
        self.assertNotEqual(rows[0]['id'],old)
        self.assertEqual(self.kb.rebuild.status('p')['applied_version'],STRATEGY_VERSION)
        self.assertTrue(self.kb.context('p','退款需要什么材料'))
    def test_pause_restart_delete_and_account_isolation(self):
        self.add('a');self.add('b');self.add('x','other')
        self.kb.rebuild.start('p');self.kb.rebuild.step('p',self.model,batch=1)
        self.kb.rebuild.control('p');self.assertFalse(self.kb.rebuild.step('p',self.model))
        row=next(r for r in self.kb.search('p') if r['message_id']=='a');self.kb.remove('p',row['id'])
        self.kb=ChatKnowledge(self.path);self.kb.rebuild.control('p',resume=True);self.finish()
        self.assertEqual(len(self.kb.search('other')),1)
        self.add('a');self.assertFalse(any(r['message_id']=='a' for r in self.kb.search('p')))
        self.assertFalse(any(s['key']=='a' for r in self.kb.topics.list('p') for s in r['sources']))
    def test_failure_keeps_old_and_retry(self):
        self.add('a');self.kb.topics.update('p',self.model);old=self.kb.topics.list('p')[0]['id'];self.kb.rebuild.start('p')
        self.kb.rebuild.step('p',self.model)
        bad=Model(lambda d:dict(groups=[],ignored=[]))
        self.assertFalse(self.kb.rebuild.step('p',bad));self.assertEqual(self.kb.topics.list('p')[0]['id'],old)
        self.assertTrue(self.kb.rebuild.status('p')['error'])
        self.kb.rebuild.control('p');self.kb.rebuild.control('p',resume=True)
        shadow=self.kb.rebuild.shadow(self.kb.rebuild.job('p'))
        with shadow.db() as db:db.execute('DELETE FROM topic_jobs')
        self.finish()
    def test_deletion_during_model_never_resurrects(self):
        self.add('a');self.kb.rebuild.start('p');self.kb.rebuild.step('p',self.model)
        entry=self.kb.search('p')[0]
        def result(d):
            self.kb.remove('p',entry['id'])
            return dict(groups=[group(['a'],title='退款规则',conclusion='需要订单号和支付凭证')],ignored=[])
        self.kb.rebuild.step('p',Model(result));self.finish()
        self.assertEqual(self.kb.context('p','退款规则'),[])
    def test_permission_revocation_and_new_message_during_summary(self):
        self.add('a');self.kb.rebuild.start('p');self.kb.rebuild.step('p',self.model)
        self.assertFalse(self.kb.rebuild.step('p',self.model,allowed=lambda:False))
        def result(d):
            self.add('b')
            return dict(groups=[group(['a'],title='退款规则',conclusion='需要订单号和支付凭证')],ignored=[])
        self.kb.rebuild.step('p',Model(result));self.assertEqual(self.kb.rebuild.job('p')['status'],'running');self.finish()
        self.assertEqual({r['message_id'] for r in self.kb.search('p')},{'a','b'})

    def test_strategy_change_can_restart_and_versions_remain_old_until_success(self):
        from unittest.mock import patch
        self.add('a');self.kb.rebuild.start('p');self.kb.rebuild.control('p')
        old=self.kb.rebuild.job('p')['run']
        with patch('assistant_app.knowledge_rebuild.STRATEGY_VERSION','next'):
            self.kb.rebuild.start('p');self.assertNotEqual(self.kb.rebuild.job('p')['run'],old)
            self.assertTrue(self.kb.rebuild.status('p')['needs_rebuild']);self.finish()
            self.assertEqual(self.kb.rebuild.status('p')['applied_version'],'next')
    def test_commit_failure_rolls_back_old_knowledge(self):
        self.add('a');self.kb.topics.update('p',self.model);old=self.kb.topics.list('p')[0]['id'];self.kb.rebuild.start('p')
        self.kb.rebuild.step('p',self.model)
        with self.kb.db() as db:
            db.execute("CREATE TRIGGER fail_publish BEFORE INSERT ON knowledge_versions BEGIN SELECT RAISE(ABORT,'test'); END")
        self.kb.rebuild.step('p',self.model)
        self.assertEqual(self.kb.rebuild.job('p')['status'],'failed')
        self.assertEqual(self.kb.topics.list('p')[0]['id'],old)
        with self.kb.db() as db:db.execute('DROP TRIGGER fail_publish')
        self.kb.rebuild.control('p',resume=True);self.finish()
    def test_manual_deletion_erases_replay_payload_and_ignores_it_on_resume(self):
        self.add('a');self.kb.rebuild.start('p');self.kb.remove('p',self.kb.search('p')[0]['id'])
        with self.kb.db() as db:self.assertEqual(db.execute('SELECT data FROM knowledge_rebuild_inputs').fetchone()[0],'{}')
        self.finish();self.assertEqual(self.kb.search('p'),[])

    def test_missing_staging_file_replays_durable_inputs(self):
        self.add('a');self.kb.rebuild.start('p');self.kb.rebuild.step('p',self.model)
        job=self.kb.rebuild.job('p');self.kb.rebuild.path(job['run']).unlink()
        self.kb=ChatKnowledge(self.path);self.finish()
        self.assertEqual(len(self.kb.search('p')),1)

    def test_live_progress_includes_pending_during_replay_and_is_read_only(self):
        self.add('a');self.add('b');self.kb.rebuild.start('p')
        job=self.kb.rebuild.job('p');self.assertFalse(self.kb.rebuild.path(job['run']).exists())
        self.kb.rebuild.status('p');self.assertFalse(self.kb.rebuild.path(job['run']).exists())
        self.kb.rebuild.step('p',self.model,batch=1)
        status=self.kb.rebuild.status('p')
        self.assertEqual(status['progress']['done'],1);self.assertEqual(status['progress']['total'],2)
        self.assertEqual(status['summary_progress']['total'],1);self.assertEqual(status['summary_progress']['done'],0)
        self.finish();status=self.kb.rebuild.status('p');self.assertEqual(status['summary_progress']['done'],2)
