import tempfile
import unittest
from pathlib import Path
from assistant_app.memory import Memory, classify_reply


class MemoryTests(unittest.TestCase):
    def task(self):
        return dict(id='task', profile='corp', kind='group', target='cid1', sender='同事',
                    event_key='corp:cid1:msg-question', text='如何配置故事入口', draft='请提供配置', created=100)

    def message(self, **changes):
        return dict(dict(messageId='reply', senderId='me', conversationId='cid1',
                         text='我看下配置，稍后同步', quotedMessage={'messageId':'msg-question'}), **changes)

    def test_only_verified_self_and_exact_quote_are_automatic(self):
        self.assertEqual(classify_reply(self.task(), self.message(), 'me', 'cid1'), 'learned')
        self.assertIsNone(classify_reply(self.task(), self.message(senderId='other'), 'me', 'cid1'))
        self.assertIsNone(classify_reply(self.task(), self.message(conversationId='other'), 'me', 'cid1'))
        self.assertIsNone(classify_reply(self.task(), self.message(quotedMessage={}), 'me', 'cid1'))
        self.assertIsNone(classify_reply(self.task(), self.message(quotedMessage={'messageId':'different'}), 'me', 'cid1'))
        self.assertIsNone(classify_reply(self.task(), self.message(text='请提供配置'), 'me', 'cid1'))
        self.assertIsNone(classify_reply(self.task(), self.message(messageAiSendFlag='DWS'), 'me', 'cid1'))

    def test_dedup_delete_and_account_isolation(self):
        with tempfile.TemporaryDirectory() as root:
            memory=Memory(Path(root)/'memory.db')
            task=self.task()
            memory.add(task, self.message(), 'learned')
            memory.add(task, self.message(), 'learned')
            self.assertEqual(len(memory.list()),1)
            self.assertEqual(len(memory.context(task)['examples']),1)
            self.assertEqual(memory.context(dict(task,profile='other'))['examples'],[])
            sample=memory.list()[0]
            memory.remove(sample['id'])
            memory.add(task,self.message(),'learned')
            self.assertEqual(memory.list(),[])
            self.assertEqual(memory.context(task)['examples'],[])

    def test_pending_and_media_are_discarded_on_upgrade(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'memory.db';memory=Memory(path);task=self.task()
            memory.add(task,self.message(),'learned')
            with memory.db() as db:db.execute("UPDATE samples SET status='pending'")
            memory=Memory(path)
            self.assertEqual(memory.list(),[])
            self.assertFalse(memory.add(task,self.message(),'learned'))
            self.assertFalse(memory.add(task,self.message(text='[图片消息](mediaId=123)'),'learned'))
            self.assertFalse(memory.add(task,self.message(),'pending'))

    def test_private_adjacent_reply_and_interruptions(self):
        task=dict(self.task(),kind='private')
        original=dict(messageId='msg-question',senderId='peer',conversationId='cid1',text=task['text'],createTime='2026-12-10 10:00:00')
        reply=self.message(quotedMessage={},createTime='2026-12-10 10:01:00')
        self.assertEqual(classify_reply(task,reply,'me','cid1',[reply,original]),'learned')
        interrupt=dict(original,messageId='unrelated',text='其他问题',createTime='2026-12-10 10:00:30')
        self.assertIsNone(classify_reply(task,reply,'me','cid1',[original,interrupt,reply]))
        self.assertIsNone(classify_reply(self.task(),reply,'me','cid1',[original,reply]))
        self.assertIsNone(classify_reply(task,reply,'me','cid1',[reply]))
        late=dict(reply,createTime='2026-12-10 10:10:00')
        self.assertIsNone(classify_reply(task,late,'me','cid1',[original,late]))

    def test_media_noise_never_learned_even_with_quote(self):
        for text in ['[图片消息](mediaId=abc)','注意：如需下载使用dws chat message download-media命令下载','[语音消息]']:
            self.assertIsNone(classify_reply(self.task(),self.message(text=text),'me','cid1'))



class MemoryServiceTests(unittest.TestCase):
    def test_sync_learns_only_current_account_sent_quote(self):
        from unittest.mock import patch
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import time
        from assistant_app.service import Service
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            cfg=service.config.get();cfg['memory_enabled']=True;service.config.save(cfg)
            task=service.store.ingest(dict(key='cid1:question',profile='corp',kind='group',target='cid1',sender='同事',text='请确认配置',source='live'))
            with service.memory.db() as db:
                db.execute("UPDATE state SET value='0' WHERE key='since'")
            stamp=datetime.fromtimestamp(time.time()+2,ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
            message=dict(messageId='reply',senderId='self',conversationId='cid1',text='我确认下配置',createTime=stamp,quotedMessage={'messageId':'question'})
            with patch('assistant_app.service.identity',return_value=dict(corp_id='corp',user_id='user')), patch('assistant_app.service.own_open_id',return_value='self'), patch('assistant_app.service.conversation_link',return_value={'url':'dingtalk://dingtalkclient/page/conversation?openConversationId=cid1'}), patch('assistant_app.service.recent_reply_messages',return_value=[message]):
                service.sync_memory()
                service.sync_memory()
            samples=service.memory.list()
            self.assertEqual(len(samples),1)
            self.assertEqual(samples[0]['profile'],'corp:user')
            self.assertEqual(samples[0]['status'],'learned')
            cfg['memory_enabled']=False;service.config.save(cfg)
            with patch('assistant_app.service.identity') as identify:
                service.sync_memory()
                identify.assert_not_called()


class StylePromptTests(unittest.TestCase):
    def test_only_enabled_memory_enters_answer_prompt(self):
        from assistant_app.analysis import Analyzer
        class Model:
            def __init__(self): self.prompts=[]
            def complete(self,prompt,schema):
                self.prompts.append(prompt)
                if 'project_id' in schema['properties']:
                    return dict(intent='notification',project_id='',confidence=0,keywords=[])
                return dict(summary='通知',analysis='无需专门回复',reply='收到',uncertainties=[],evidence=[])
        for enabled in [True,False]:
            model=Model()
            Analyzer(model).analyze(dict(project_id='',text='通知'),dict(projects=[],memory_enabled=enabled,
                reply_style={'examples':[{'reply':'独有风格样本'}]},style_preferences='短句'),[])
            self.assertEqual('独有风格样本' in model.prompts[-1],enabled)
            self.assertNotIn('独有风格样本',model.prompts[0])
