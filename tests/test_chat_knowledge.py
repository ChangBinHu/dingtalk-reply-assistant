import tempfile
import unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge

class ChatKnowledgeTests(unittest.TestCase):
    def msg(self,**kw):
        return dict(dict(profile='corp:me',key='c:1',target='c',kind='group',sender='同事',text='退款规则：支付后七天内可以申请退款，需要订单号。',timestamp='2026-12-09'),**kw)
    def test_dedupe_delete_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'knowledge.db')
            self.assertEqual(kb.ingest(self.msg()),'stored')
            self.assertEqual(kb.ingest(self.msg()),'duplicate')
            self.assertEqual(len(kb.search('corp:me','退款')),1)
            self.assertEqual(kb.search('other','退款'),[])
            row=kb.search('corp:me','退款')[0];kb.remove('corp:me',row['id'])
            self.assertEqual(kb.ingest(self.msg()),'duplicate')
            self.assertEqual(kb.search('corp:me','退款'),[])
    def test_filter_before_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'knowledge.db')
            for i,t in enumerate(['收到','明天下午三点开会，入会链接 xxx','今晚一起吃饭吗','password: abcsecret，接口配置','最近通话：张三、李四']):
                self.assertEqual(kb.ingest(self.msg(key=str(i),text=t)),'filtered')
            self.assertEqual(kb.search('corp:me',''),[])
            self.assertNotIn(b'abcsecret',Path(kb.path).read_bytes())
    def test_bounded_retrieval_preserves_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'knowledge.db')
            for i in range(8):kb.ingest(self.msg(key=str(i),text=f'退款规则版本{i}：支付后七天内申请，需要订单号。'))
            rows=kb.context('corp:me','退款需要什么')
            self.assertLessEqual(len(rows),4)
            self.assertTrue(all(r['target']=='c' and r['timestamp'] for r in rows))
            self.assertEqual(kb.context('corp:me','天气怎样'),[])

    def test_source_id_and_timestamp_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(timestamp=1796774400000))
            row=kb.search('corp:me')[0]
            self.assertEqual(row['message_id'],'c:1')
            self.assertRegex(row['timestamp'],r'^\d{4}-\d{2}-\d{2} ')

    def test_knowledge_events_do_not_create_reply_tasks(self):
        from assistant_app.dingtalk import parse_event
        from assistant_app.service import Service
        raw=dict(type='user_im_message_receive_group_all',message_id='m1',conversation_id='g1',
                 sender='本人',sender_open_dingtalk_id='me',content=self.msg()['text'])
        self.assertIsNone(parse_event(raw))
        msg=parse_event(raw,knowledge=True)
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            service.config.save(dict(service.config.get(),knowledge_enabled=True))
            service.receive_knowledge(msg,'corp:me')
            self.assertEqual(service.chat_knowledge.stats('corp:me')['count'],1)
            self.assertEqual(service.store.list(),[])
            service.stop()

    def test_codex_sharing_requires_permission(self):
        from assistant_app.analysis import Analyzer
        class Model:
            def __init__(self):self.prompts=[]
            def complete(self,prompt,schema):
                self.prompts.append(prompt)
                if 'project_id' in schema['properties']:
                    return dict(project_id='',confidence=0,keywords=[],intent='question')
                return dict(summary='规则',analysis='历史规则',reply='请核实订单号',uncertainties=[],evidence=[])
        for enabled in (False,True):
            model=Model()
            _,_,snap=Analyzer(model).analyze(dict(project_id='',text='退款规则是什么'),
                dict(projects=[],knowledge_share=enabled,chat_knowledge=[dict(body='LOCAL_KNOWLEDGE_MARKER')]),[])
            self.assertEqual(any('LOCAL_KNOWLEDGE_MARKER' in p for p in model.prompts),enabled)
            self.assertEqual(bool(snap['chat_knowledge']),enabled)

    def test_casual_topic_mentions_and_unpunctuated_questions_are_not_facts(self):
        from assistant_app.chat_knowledge import extract
        for text in ['嗯嗯，得看看他们接口有没有暴露相关能力或者接口',
                     '@同事 老师，麻烦问一下，这几个模型有即将下线的消息吗',
                     '这里聊天重置功能要做吗，我看原来聊天室会调用清理接口',
                     '明天下午开会讨论接口设计方案',
                     '今晚一起吃饭聊聊新模型吧']:
            self.assertEqual(extract(text),'',text)
        self.assertEqual(extract('退款规则：支付后七天内申请，需要订单号。'),'退款规则：支付后七天内申请，需要订单号。')
        self.assertTrue(extract('判断接口是否开放使用 visible 字段，false 表示隐藏。'))

    def test_raw_event_preserves_source_time_and_own_reply(self):
        import json
        from assistant_app.dingtalk import parse_event
        event=dict(event_type='user_im_message_receive_group_all',event_born_time=1796774400000,
            data=json.dumps(dict(subject=dict(isSelfLoop=True),payload=dict(body=dict(openConversationId='g',openMessageId='m',sender='本人',senderOpenDingTalkId='me',content=self.msg()['text'])))))
        self.assertIsNone(parse_event(event))
        msg=parse_event(event,knowledge=True)
        self.assertEqual(msg['timestamp'],'1796774400000')
        self.assertEqual(msg['key'],'m')
