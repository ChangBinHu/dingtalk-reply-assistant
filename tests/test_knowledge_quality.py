import tempfile,unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge
from tests.test_topic_knowledge import Model,group

class QualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.kb=ChatKnowledge(Path(self.tmp.name)/'kb.db')
    def tearDown(self):self.tmp.cleanup()
    def msg(self,key,text):return dict(profile='p',target='c',kind='group',key=key,text=text,timestamp='2026-12-10 10:00:00')
    def test_open_questions_are_context_not_answer_evidence(self):
        self.kb.ingest(self.msg('q','退款接口应该需要哪些参数？'))
        g=group(['q'],title='退款参数',conclusion='尚未有答案');g.update(knowledge_type='open',facts=[])
        self.assertTrue(self.kb.topics.update('p',Model(lambda d:dict(groups=[g],ignored=[]))))
        self.assertEqual(self.kb.context('p','退款参数'),[])
    def test_invented_quote_is_rejected(self):
        self.kb.ingest(self.msg('a','退款接口规则：必须携带订单号。'))
        g=group(['a'],conclusion='不需要订单号');g.update(knowledge_type='confirmed',facts=[dict(text='不需要订单号',evidence=[dict(message_id='a',quote='不需要订单号')])])
        self.assertTrue(self.kb.topics.update('p',Model(lambda d:dict(groups=[g],ignored=[]))))
        row=self.kb.topics.list('p')[0]
        self.assertEqual(row['knowledge_type'],'tentative');self.assertEqual(row['facts'],[])
        self.assertEqual(row['conclusion'],'');self.assertTrue(row['sources'])
        self.assertEqual(self.kb.context('p','退款接口订单号'),[])
    def test_generic_requests_and_self_asserted_memory_are_not_facts(self):
        for i,text in enumerate(['请提供接口地址、版本和报错信息，我帮你进一步排查。','已经牢牢记下接口配置，下次一定优先用这个流程。','收到，我会第一时间查看接口问题。']):
            self.kb.ingest(self.msg(str(i),text))
        self.assertEqual(self.kb.stats('p')['count'],0)
        self.assertEqual(self.kb.topics.status('p')['pending'],0)
    def test_facts_require_substantive_source_not_just_ack(self):
        self.kb.ingest(self.msg('q','退款接口是否允许匿名请求？'))
        g=group(['q'],conclusion='允许匿名请求');g.update(knowledge_type='confirmed',facts=[dict(text='允许匿名请求',evidence=[dict(message_id='q',quote='退款接口是否允许匿名请求？')])])
        self.assertTrue(self.kb.topics.update('p',Model(lambda d:dict(groups=[g],ignored=[]))))
        self.assertEqual(self.kb.topics.list('p')[0]['knowledge_type'],'tentative')
        self.assertEqual(self.kb.context('p','退款接口匿名请求'),[])
    def test_tentative_topic_cannot_leak_through_legacy_fragment(self):
        self.kb.ingest(self.msg('a','接口故障原因可能是缓存异常，需要进一步确认。'))
        g=group(['a'],title='接口故障',conclusion='可能是缓存');g.update(knowledge_type='tentative',facts=[])
        self.kb.topics.update('p',Model(lambda d:dict(groups=[g],ignored=[])))
        self.assertEqual(self.kb.context('p','接口故障'),[])
    def test_single_generic_word_does_not_retrieve_unrelated_answer(self):
        self.kb.ingest(self.msg('a','退款规则：必须提供订单号和支付凭证。'))
        self.assertEqual(self.kb.context('p','支付异常原因是什么'),[])
