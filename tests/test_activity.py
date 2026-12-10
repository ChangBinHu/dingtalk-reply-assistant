import tempfile
import unittest
from pathlib import Path
from assistant_app.service import Service


class ActivityTests(unittest.TestCase):
    def test_avatar_and_animation_share_one_switch(self):
        from assistant_app.config import validate_config, Config
        self.assertTrue(validate_config({})['assistant_animation'])
        with self.assertRaises(ValueError):
            validate_config({'assistant_animation': 'false'})
        for avatar in (False,True):
            for notifications in (False,True):
                with self.subTest(avatar=avatar,notifications=notifications),tempfile.TemporaryDirectory() as tmp:
                    service=Service(Path(tmp))
                    cfg=service.config.get()
                    cfg.update(assistant_avatar=avatar,assistant_animation=not avatar,notifications=notifications)
                    service.config.save(cfg)
                    feed=service.activity()
                    self.assertEqual(feed['show_avatar'],avatar)
                    self.assertEqual(feed['animate_avatar'],avatar)
                    self.assertEqual(feed['enabled'],avatar or notifications)
                    self.assertEqual(Config(service.config.path).get()['assistant_animation'],avatar)

    def test_only_live_pending_tasks_with_bounded_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            for n, status in enumerate(['queued','analyzing','review','needs_project','failed','sent','dismissed']):
                task=service.store.ingest(dict(key=str(n),kind='group',target='cid'+str(n),sender='同事',
                                              text='问题',source='live'))
                service.store.update(task['id'],{'queued'},{'status':status,'draft':'答'*300})
            service.sample('试运行')
            result=service.activity()
            self.assertEqual(result['total'],5)
            self.assertEqual(len(result['items']),5)
            self.assertTrue(all(len(x['detail'])<=121 for x in result['items']))
            self.assertEqual({x['phase'] for x in result['items']},{'发现待处理消息','处理中','待确认','需要介入'})
            self.assertTrue(result['items'][0]['target'].startswith('cid'))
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

    def test_latest_per_conversation_not_sender_or_analysis_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            def add(key, kind, target, sender, profile='corp:me'):
                return service.store.ingest(dict(key=key,kind=kind,target=target,sender=sender,
                    text='问题'+key,source='live',profile=profile))
            old=add('old','private','peer','同事')
            new=add('new','private','peer','同事')
            group_old=add('group-old','group','cid','甲')
            group_new=add('group-new','group','cid','乙')
            other=add('other-group','group','cid-other','乙')
            account=add('other-account','private','peer','同事','other:me')
            service.store.update(old['id'],{'queued'},{'status':'review','draft':'旧消息刚完成分析'})
            result=service.activity()
            self.assertEqual(result['total'],4)
            self.assertEqual({x['id'] for x in result['items']},{new['id'],group_new['id'],other['id'],account['id']})
            self.assertEqual(len(service.store.list()),6)

    def test_completed_latest_does_not_bring_back_older_reminder(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            for key in ['old','new']:
                latest=service.store.ingest(dict(key=key,kind='private',target='peer',sender='同事',text='问题',source='live'))
            service.store.dismiss(latest['id'],latest['version'])
            self.assertEqual(service.activity()['items'],[])
