import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant_app.service import Service
from assistant_app.store import Conflict


class ReplyStateTests(unittest.TestCase):
    def test_resolved_task_cannot_be_revived_by_late_analysis_or_sent(self):
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            task=service.store.ingest(dict(key='question',kind='private',target='peer',sender='同事',text='问题',source='live'))
            running=service.store.start_analysis(task['id'],'')
            closed=service.store.resolve(task['id'],running['version'],'已回复')
            with self.assertRaises(Conflict):
                service.store.finish_analysis(task['id'],{'reply':'迟到的草稿'}, {})
            with self.assertRaises(Conflict):
                service.store.claim_send(task['id'],closed['version'],True)
            self.assertEqual(service.store.get(task['id'])['status'],'resolved')

    def task(self, kind='private'):
        return dict(event_key='corp:peer:question', kind=kind, target='peer' if kind=='private' else 'cid')

    def msg(self, mid, sender, second, text='内容', quote=None, cid='cid'):
        return dict(messageId=mid,senderId=sender,createTime=f'2026-12-09 17:43:{second:02}',
                    conversationId=cid,text=text,quotedMessage={'messageId':quote} if quote else {})

    def test_private_answer_then_ok_retires_original(self):
        from assistant_app.reply_state import reply_resolution
        messages=[self.msg('ok','peer',40,'ok'),self.msg('answer','me',24,'很小的'),self.msg('question','peer',1)]
        verified,reason=reply_resolution(self.task(),messages,'me','cid')
        self.assertTrue(verified)
        self.assertIn('已在钉钉回复',reason)

    def test_unknown_original_or_account_and_equal_timestamps_fail_closed(self):
        from assistant_app.reply_state import reply_resolution
        for messages,own,cid in [([self.msg('answer','me',24)],'me','cid'),
                                 ([self.msg('question','peer',1)],'', 'cid'),
                                 ([self.msg('question','peer',1)],'me','different'),
                                 ([self.msg('question','peer',1),self.msg('answer','me',1)],'me','cid')]:
            self.assertEqual(reply_resolution(self.task(),messages,own,cid),(False,''))

    def test_new_question_stays_pending_and_supersedes_old_draft(self):
        from assistant_app.reply_state import reply_resolution
        messages=[self.msg('question','peer',1),self.msg('answer','me',24),self.msg('new','peer',40,'另外一个问题？')]
        new=dict(self.task(),event_key='corp:peer:new')
        self.assertEqual(reply_resolution(new,messages,'me','cid'),(True,''))
        messages=[self.msg('question','peer',1),self.msg('new','peer',40,'补充需求')]
        self.assertIn('新消息',reply_resolution(self.task(),messages,'me','cid')[1])

    def test_group_requires_exact_self_quote(self):
        from assistant_app.reply_state import reply_resolution
        original=self.msg('question','peer',1)
        for reply in [self.msg('answer','me',24),self.msg('answer','me',24,quote='another'),self.msg('answer','other',24,quote='question')]:
            self.assertEqual(reply_resolution(self.task('group'),[original,reply],'me','cid'),(True,''))
        self.assertIn('已在钉钉回复',reply_resolution(self.task('group'),[original,self.msg('answer','me',24,quote='question')],'me','cid')[1])

    def test_acknowledgements_are_exact_not_substring_matches(self):
        from assistant_app.reply_state import is_acknowledgement
        for text in ['ok',' OK！ ','收到。','好的','谢谢','👍']:
            self.assertTrue(is_acknowledgement(text),text)
        for text in ['ok?','收到报错了','好的，但接口还是失败','谢谢，另外有个问题','token 错误','']:
            self.assertFalse(is_acknowledgement(text),text)

    def test_receive_ack_is_closed_without_analysis_and_kept_in_history(self):
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            service.receive(dict(key='peer:ack',kind='private',target='peer',sender='同事',sender_id='peer',text='ok',source='live'),'corp:account','me')
            self.assertEqual(service.store.list()[0]['status'],'resolved')
            self.assertIsNone(service.store.next_queued())
            self.assertEqual(service.activity()['items'],[])

    def test_reconcile_closes_only_matching_conversation_without_sending(self):
        with tempfile.TemporaryDirectory() as root:
            sent=[];service=Service(Path(root),sender=lambda t:sent.append(t))
            original=service.store.ingest(dict(key='peer:question',kind='private',target='peer',sender='同事',text='性能问题',source='live',profile='corp:account'))
            unrelated=service.store.ingest(dict(key='other:question2',kind='private',target='other',sender='其他人',text='另一个问题',source='live',profile='corp:account'))
            with patch('assistant_app.service.identity',return_value={'corp_id':'corp','user_id':'account'}),patch('assistant_app.service.own_open_id',return_value='me'),patch('assistant_app.service.conversation_link',return_value={'url':'dingtalk://dingtalkclient/page/conversation?openConversationId=cid'}),patch('assistant_app.service.recent_reply_messages',return_value=[self.msg('question','peer',1),self.msg('answer','me',24)]):
                result=service.reconcile_reply(original['id'],original['version'])
            self.assertTrue(result['verified'])
            self.assertEqual(result['task']['status'],'resolved')
            self.assertEqual(service.store.get(unrelated['id'])['status'],'queued')
            self.assertEqual(sent,[])

    def test_reconcile_reads_independent_facts_in_parallel_and_rechecks_each_time(self):
        import threading
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            task=service.store.ingest(dict(key='peer:question',kind='private',target='peer',sender='同事',
                text='性能问题',source='live',profile='corp:account'))
            barrier=threading.Barrier(3,timeout=2)
            def own(*args):
                barrier.wait();return 'me'
            def link(*args):
                barrier.wait();return {'url':'dingtalk://dingtalkclient/page/conversation?openConversationId=cid'}
            def messages(*args):
                barrier.wait();return [self.msg('question','peer',1)]
            with patch('assistant_app.service.identity',return_value={'corp_id':'corp','user_id':'account'}), \
                 patch('assistant_app.service.own_open_id',side_effect=own) as lookup, \
                 patch('assistant_app.service.conversation_link',side_effect=link), \
                 patch('assistant_app.service.recent_reply_messages',side_effect=messages):
                for _ in range(2):
                    self.assertTrue(service.reconcile_reply(task['id'],task['version'])['verified'])
                self.assertEqual(lookup.call_count,2)  # adoption must not reuse a display check

    def test_account_switch_on_adoption_blocks_old_task_and_updates_cache(self):
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            task=service.store.ingest(dict(key='peer:question',kind='private',target='peer',sender='同事',
                text='问题',source='live',profile='corp:account'))
            with patch('assistant_app.service.identity',return_value={'corp_id':'corp','user_id':'account'}):
                service.account_cache.get('corp:account')
            with patch('assistant_app.service.identity',return_value={'corp_id':'corp','user_id':'different'}), \
                 patch('assistant_app.service.recent_reply_messages') as messages:
                with self.assertRaisesRegex(ValueError,'无法核对任务账号'):
                    service.reconcile_reply(task['id'],task['version'])
                messages.assert_not_called()
            self.assertEqual(service.account_cache.get('corp:account')['user_id'],'different')
