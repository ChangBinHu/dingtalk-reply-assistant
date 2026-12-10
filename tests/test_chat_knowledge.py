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

    def test_domain_answer_and_adjacent_private_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            question=self.msg(key='q',kind='private',sender_id='other',text='zuoyebang.cc 域名下的站点打不开，要配置吗',timestamp='2026-11-02 18:58:00')
            answer=self.msg(key='a',kind='private',sender_id='me',text='看到这个域名打不开，替换为 yekework.com',timestamp='2026-11-02 18:59:00')
            kb.ingest(question);kb.ingest(answer)
            rows=kb.context('corp:me','zuoyebang.cc 为啥不能用了')
            self.assertTrue(rows)
            self.assertIn('yekework.com',rows[0]['body'])
            self.assertIn('q',rows[0]['body'])
            self.assertNotIn('yukework.com',rows[0]['body'])

    def test_domain_pair_reverse_history_order_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(key='a',kind='private',sender_id='me',text='看到这个域名打不开，替换为 yekework.com',timestamp='2026-11-02 18:59:00'))
            kb.ingest(self.msg(key='q',kind='private',sender_id='other',text='zuoyebang.cc 站点打不开，要配置吗',timestamp='2026-11-02 18:58:00'))
            self.assertTrue(kb.context('corp:me','zuoyebang.cc'))
            self.assertEqual(kb.context('other','zuoyebang.cc'),[])

    def test_exact_domain_outranks_recent_generic_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(key='old',text='域名迁移规则：zuoyebang.cc 替换为 yekework.com',timestamp='2020-01-01'))
            for i in range(105):
                kb.ingest(self.msg(key=str(i),text=f'接口配置说明{i}：当前不能使用临时接口，需要等待部署。'))
            rows=kb.context('corp:me','zuoyebang.cc 为啥不能用了')
            self.assertEqual(rows[0]['message_id'],'old')

    def test_sample_binds_verified_account(self):
        from assistant_app.service import Service
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            service=Service(Path(tmp))
            with patch.object(service,'knowledge_profile',return_value='corp:me'):
                task=service.sample('zuoyebang.cc 为啥不能用了')
            self.assertEqual(task['profile'],'corp:me')
            service.stop()

    def test_explicit_quote_preserves_question_with_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(text='看到这个域名打不开，替换为 yekework.com',quoted=dict(messageId='q',conversationId='c',text='zuoyebang.cc 为什么打不开？')))
            self.assertIn('显式引用',kb.context('corp:me','zuoyebang.cc')[0]['body'])

    def test_does_not_link_different_chat_group_or_sensitive_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            for kind,target,text in [('private','elsewhere','zuoyebang.cc 打不开'),('group','c','zuoyebang.cc 打不开'),('private','c','zuoyebang.cc 打不开 password: abcsecret')]:
                kb.ingest(self.msg(key=target+kind,kind=kind,target=target,sender_id='other',text=text,timestamp='2026-11-02 18:58:00'))
            kb.ingest(self.msg(key='a',kind='private',sender_id='me',text='看到这个域名打不开，替换为 yekework.com',timestamp='2026-11-02 18:59:00'))
            self.assertEqual(kb.context('corp:me','zuoyebang.cc'),[])
            self.assertNotIn(b'abcsecret',Path(kb.path).read_bytes())

    def test_trial_worker_uses_only_bound_current_account_knowledge(self):
        import time
        from assistant_app.service import Service
        from unittest.mock import patch
        class Analysis:
            def __init__(self): self.configs=[]
            def analyze(self, task, cfg, context):
                lookup=cfg.get('_knowledge_lookup')
                self.configs.append(dict(cfg,chat_knowledge=lookup(task['text']) if callable(lookup) else []))
                return '',dict(summary='测试',reply='仅本地草稿'),{}
        for changed in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                analysis=Analysis();service=Service(Path(tmp),analyzer=analysis)
                service.config.save(dict(service.config.get(),knowledge_share=True,notifications=False))
                service.chat_knowledge.ingest(self.msg(text='域名规则：zuoyebang.cc 替换为 yekework.com'))
                with patch.object(service,'knowledge_profile',return_value='corp:me'):
                    task=service.sample('zuoyebang.cc 为啥不能用了')
                with patch.object(service.account_cache,'get',return_value=dict(corp_id='corp',user_id='other' if changed else 'me')):
                    service.start(listen=False)
                    try:
                        deadline=time.monotonic()+3
                        while not analysis.configs and time.monotonic()<deadline:time.sleep(.01)
                        self.assertTrue(analysis.configs)
                        self.assertEqual(bool(analysis.configs[0]['chat_knowledge']),not changed)
                        self.assertEqual(task['source'],'sample')
                    finally:
                        service.stop();service.worker.join(3)

    def test_domain_alias_prefers_migration_over_generic_and_recent_noise(self):
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(key='migration',text='zuoyebang.cc域名下站点打不开，域名迁移：替换为yekework.com',timestamp='2020-01-01'))
            for i in range(110):kb.ingest(self.msg(key=str(i),text=f'Redis 配置说明{i}：访问网络需要权限，参考 https://docs.zuoyebang.com/redis',timestamp='2026-12-10'))
            rows=kb.context('corp:me','zuoyebang域名为啥不能访问了')
            self.assertEqual(rows[0]['message_id'],'migration')
            self.assertEqual(kb.context('corp:me','unknownbrand域名不能访问了'),[])

    def test_domain_next_to_chinese_is_recognized(self):
        from assistant_app.chat_knowledge import DOMAIN
        self.assertEqual(DOMAIN.findall('zuoyebang.cc域名迁移：替换为yekework.com'),['zuoyebang.cc','yekework.com'])

    def test_topic_does_not_hide_more_relevant_unclustered_fragment(self):
        from tests.test_topic_knowledge import Model,group
        with tempfile.TemporaryDirectory() as tmp:
            kb=ChatKnowledge(Path(tmp)/'kb.db')
            kb.ingest(self.msg(key='redis',text='Redis配置：访问 docs.zuoyebang.com 的文档'))
            kb.topics.update('corp:me',Model(lambda d:dict(groups=[group(['redis'],title='Redis文档',conclusion='访问 docs.zuoyebang.com')],ignored=[])))
            kb.ingest(self.msg(key='migration',text='zuoyebang.cc 域名迁移：替换为 yekework.com'))
            rows=kb.context('corp:me','zuoyebang域名为什么打不开')
            self.assertEqual(rows[0]['message_id'],'migration')
