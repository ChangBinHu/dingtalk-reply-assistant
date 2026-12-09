import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from assistant_app.bot_filter import BotFilter, find_bot_ids
from assistant_app.service import Service


class BotFilterTests(unittest.TestCase):
    def test_exact_id_not_name_and_account_isolation(self):
        reader=Mock(return_value={'robot'})
        f=BotFilter(reader)
        bot=dict(source='live',kind='private',target='robot',sender='通知',profile='corp:me')
        self.assertTrue(f.is_bot(bot))
        self.assertTrue(f.is_bot(bot))
        self.assertEqual(reader.call_count,1)
        self.assertFalse(f.is_bot(dict(bot,target='human')))
        self.assertTrue(f.is_bot(dict(bot,profile='other:me')))
        self.assertEqual(reader.call_count,3)
        self.assertFalse(f.is_bot(dict(bot,source='sample')))
        self.assertFalse(f.is_bot(dict(bot,kind='group',target='group')))
        self.assertTrue(f.is_bot(dict(bot,kind='group',target='group',sender_id='robot')))

    def test_failure_does_not_filter_or_cache(self):
        f=BotFilter(Mock(side_effect=[ValueError('unavailable'),{'robot'}]))
        msg=dict(source='live',kind='private',target='robot',sender='机器人',profile='corp:me')
        self.assertFalse(f.is_bot(msg))
        self.assertTrue(f.is_bot(msg))

    def test_receive_and_old_pending_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp));service.listen_enabled=True
            service.bot_filter=BotFilter(lambda profile,name:{'robot'})
            msg=dict(key='x',kind='private',target='robot',sender_id='robot',sender='通知',text='内容',source='live')
            service.receive(msg,'corp:me','self')
            self.assertEqual(service.store.list(),[])
            old=service.store.ingest(dict(msg,profile='corp:me'))
            human=service.store.ingest(dict(msg,key='human',target='human',profile='corp:me'))
            service.dismiss_bot_tasks()
            self.assertEqual(service.store.get(old['id'])['status'],'dismissed')
            self.assertEqual(service.store.get(human['id'])['status'],'queued')
            service.stop()

    @patch('assistant_app.bot_filter.subprocess.run')
    def test_pagination_matches_only_returned_robot_ids(self, run):
        import json
        def page(bots, more, cursor):
            return Mock(returncode=0, stdout=json.dumps(dict(success=True,result=dict(bots=bots,hasMore=more,nextCursor=cursor))))
        run.side_effect=[page([],True,'next'),page([dict(botOpenDingTalkId='robot',name='same')],False,'end')]
        self.assertEqual(find_bot_ids('corp:me','same'),{'robot'})
        self.assertIn('--cursor',run.call_args.args[0])
        run.side_effect=None
        run.return_value=Mock(returncode=1,stdout='')
        with self.assertRaises(ValueError):find_bot_ids('corp:me','same')
