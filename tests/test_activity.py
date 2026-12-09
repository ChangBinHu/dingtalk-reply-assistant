import tempfile
import unittest
from pathlib import Path
from assistant_app.service import Service


class ActivityTests(unittest.TestCase):
    def test_only_live_pending_tasks_with_bounded_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            for n, status in enumerate(['queued','analyzing','review','needs_project','failed','sent','dismissed']):
                task=service.store.ingest(dict(key=str(n),kind='group',target='cid',sender='同事',
                                              text='问题',source='live'))
                service.store.update(task['id'],{'queued'},{'status':status,'draft':'答'*300})
            service.sample('试运行')
            result=service.activity()
            self.assertEqual(result['total'],5)
            self.assertEqual(len(result['items']),5)
            self.assertTrue(all(len(x['detail'])<=121 for x in result['items']))
            self.assertEqual({x['phase'] for x in result['items']},{'发现待处理消息','处理中','待确认','需要介入'})
            self.assertEqual(result['items'][0]['target'],'cid')
            self.assertEqual(result['items'][0]['text'],'问题')

    def test_message_progress_updates_same_task_without_sending(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            task=service.store.ingest(dict(key='progress',kind='private',target='user',sender='同事',text='问题',source='live'))
            self.assertEqual(service.activity()['items'][0]['phase'],'发现待处理消息')
            service.store.start_analysis(task['id'],'crushie')
            self.assertEqual(service.activity()['items'][0]['phase'],'处理中')
            service.store.finish_analysis(task['id'],{'reply':'候选回复'}, {})
            item=service.activity()['items'][0]
            self.assertEqual(item['phase'],'待确认')
            self.assertEqual(item['detail'],'候选回复')
            self.assertEqual(item['id'],task['id'])
            self.assertEqual(service.store.get(task['id'])['status'],'review')

    def test_disabled_notifications_do_not_return_message_previews(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            cfg=service.config.get()
            cfg.update(notifications=False,assistant_avatar=False)
            service.config.save(cfg)
            result=service.activity()
            self.assertFalse(result['enabled'])
            self.assertFalse(result['show_avatar'])
            self.assertEqual(result['items'],[])
            self.assertEqual(result['total'],0)
