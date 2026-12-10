import json
import tempfile
import unittest
from pathlib import Path
from assistant_app.chat_knowledge import ChatKnowledge

class Model:
    def __init__(self, fn): self.fn=fn;self.inputs=[]
    def complete(self,prompt,schema):
        data=json.loads(prompt.split('\nDATA\n')[1]);self.inputs.append(data);result=self.fn(data)
        # Test double implements the quality fields required by the model contract.
        for g in result.get('groups',[]):
            if 'knowledge_type' not in g:
                messages={m['key']:m for m in data['messages']}
                evidence=[dict(message_id=k,quote=messages[k]['text']) for k in g['message_ids'] if k in messages]
                g.update(knowledge_type='confirmed',facts=[dict(text=g['conclusion'],evidence=evidence[-4:])])
        return result

def group(ids, topic_id='', title='域名迁移', conclusion='替换为 yekework.com'):
    return dict(topic_id=topic_id,message_ids=ids,title=title,background='旧域名访问失败',conclusion=conclusion,
                unresolved='需核对目标域名',changes='保留历史说明',confidence=.95)

class TopicTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'kb.db';self.kb=ChatKnowledge(self.path)
        self.topics=self.kb.topics
    def tearDown(self):self.tmp.cleanup()
    def msg(self,key,text,**kw):
        return dict(dict(profile='p',target='c',kind='group',sender='同事',sender_id='u',key=key,text=text,timestamp='2026-12-10 10:00:00'),**kw)
    def test_initial_and_incremental_same_problem_survive_restart(self):
        self.kb.ingest(self.msg('q','zuoyebang.cc 域名下站点打不开，要配置吗'))
        self.kb.ingest(self.msg('a','域名迁移：替换为 yekework.com',quoted=dict(messageId='q',conversationId='c',text='zuoyebang.cc 域名下站点打不开，要配置吗')))
        m=Model(lambda d:dict(groups=[group(['q','a'])],ignored=[]))
        self.assertTrue(self.topics.update('p',m))
        rows=self.topics.list('p');self.assertEqual(len(rows),1);tid=rows[0]['id']
        kb=ChatKnowledge(self.path);kb.ingest(self.msg('next','域名配置已验证：yekework.com 可以使用',timestamp='2026-12-10 10:05:00'))
        kb.topics.update('p',Model(lambda d:dict(groups=[group(['next'],tid,conclusion='yekework.com 已验证可以使用')],ignored=[])))
        rows=kb.topics.list('p');self.assertEqual(len(rows),1);self.assertEqual(len(rows[0]['sources']),3)
        self.assertIn('已验证',rows[0]['conclusion']);self.assertEqual(kb.topics.list('other'),[])
        self.assertTrue(kb.context('p','zuoyebang.cc 为什么不能用'))
    def test_parallel_topics_and_scope(self):
        for key,text in [('d','域名迁移规则：替换为 yekework.com'),('r','退款规则：需要订单号及支付凭证')]:self.kb.ingest(self.msg(key,text))
        self.topics.update('p',Model(lambda d:dict(groups=[group(['d']),group(['r'],title='退款流程',conclusion='需要订单号及支付凭证')],ignored=[])))
        self.assertEqual(len(self.topics.list('p')),2)
        self.kb.ingest(self.msg('x','退款规则：需要订单号及支付凭证',target='different'))
        self.assertFalse(self.topics.update('p',Model(lambda d:dict(groups=[group(['x'],self.topics.list('p')[0]['id'])],ignored=[]))))
        self.assertEqual(len(self.topics.list('p')),2)
    def test_permission_failure_invalid_source_and_delete(self):
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        model=Model(lambda d:dict(groups=[group(['d'])],ignored=[]))
        self.assertFalse(self.topics.update('p',model,allowed=lambda:False));self.assertEqual(model.inputs,[])
        bad=Model(lambda d:dict(groups=[group(['invented'])],ignored=[]))
        self.assertFalse(self.topics.update('p',bad));self.assertEqual(self.topics.list('p'),[])
        self.assertTrue(self.topics.update('p',model,force=True))
        ident=self.topics.list('p')[0]['id'];self.kb.remove('p',ident)
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        self.topics.update('p',model,force=True)
        self.assertEqual(self.topics.list('p'),[])
    def test_non_business_and_secrets_not_persisted(self):
        for i,text in enumerate(['日程：明天 10:00-10:30 开会讨论接口','今晚一起吃饭吗','接口 password: abcsecret']):self.kb.ingest(self.msg(str(i),text))
        self.assertEqual(self.topics.status('p')['pending'],0)
        self.assertNotIn(b'abcsecret',self.path.read_bytes())

    def test_history_import_and_live_ingestion_share_topic_queue(self):
        from assistant_app.knowledge_import import KnowledgeImport
        import threading
        imp=KnowledgeImport(self.kb,reader=lambda *args:dict(messages=[self.msg('q','退款接口需要哪些参数？')],has_more=False,cursor=''))
        imp.start('p','2026-01-01');imp.thread.join(3)
        self.assertEqual(self.topics.status('p')['pending'],1)
        self.kb.ingest(self.msg('a','退款接口规则：需要订单号和支付凭证'))
        self.assertEqual(self.topics.status('p')['pending'],2)

    def test_service_summary_gate_and_account_switch(self):
        from assistant_app.service import Service
        from unittest.mock import patch
        service=Service(Path(self.tmp.name)/'service')
        service.config.save(dict(service.config.get(),knowledge_enabled=True,knowledge_share=False))
        model=Model(lambda d:dict(groups=[group(['d'])],ignored=[]))
        service.chat_knowledge.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        with patch.object(service,'knowledge_profile',return_value='p'),patch('assistant_app.service.Codex',return_value=model):
            service.update_topics();self.assertEqual(model.inputs,[])
            service.config.save(dict(service.config.get(),knowledge_share=True))
            service.update_topics();self.assertEqual(len(model.inputs),1)
        service.stop()

    def test_late_output_does_not_restore_deleted_topic(self):
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        self.topics.update('p',Model(lambda d:dict(groups=[group(['d'])],ignored=[])))
        ident=self.topics.list('p')[0]['id']
        self.kb.ingest(self.msg('e','域名配置已验证：yekework.com 可以使用'))
        def delete_during_summary(data):
            self.topics.remove('p',ident)
            return dict(groups=[group(['e'],ident)],ignored=[])
        self.assertFalse(self.topics.update('p',Model(delete_during_summary)))
        self.assertEqual(self.topics.list('p'),[])

    def test_no_invented_domain_and_no_partial_grouping(self):
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        self.assertFalse(self.topics.update('p',Model(lambda d:dict(groups=[group(['d'],conclusion='改为 invented.example.com')],ignored=[]))))
        self.assertEqual(self.topics.status('p')['pending'],1)
        self.assertFalse(self.topics.update('p',Model(lambda d:dict(groups=[],ignored=[])),force=True))
        self.assertEqual(self.topics.list('p'),[])

    def test_permission_revoked_during_summary_discards_output(self):
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com'))
        gate=[True]
        def revoke(data):
            gate[0]=False
            return dict(groups=[group(['d'])],ignored=[])
        self.assertFalse(self.topics.update('p',Model(revoke),allowed=lambda:gate[0]))
        self.assertEqual(self.topics.list('p'),[])

    def test_live_messages_take_priority_over_old_import(self):
        self.kb.ingest(self.msg('old','退款接口规则：需要订单号及支付凭证',timestamp='2020-01-01 10:00:00'))
        self.kb.ingest(self.msg('new','域名迁移规则：替换为 yekework.com',source='live',timestamp='2026-12-10 10:00:00'))
        model=Model(lambda d:dict(groups=[group(['new'])],ignored=[]))
        self.assertTrue(self.topics.update('p',model))
        self.assertEqual([m['key'] for m in model.inputs[0]['messages']],['new'])

    def test_other_conversation_is_linked_only_as_candidate(self):
        self.kb.ingest(self.msg('one','域名迁移规则：替换为 yekework.com'))
        self.topics.update('p',Model(lambda d:dict(groups=[group(['one'])],ignored=[])))
        self.kb.ingest(self.msg('two','域名配置已验证：yekework.com 可以使用',target='elsewhere'))
        self.topics.update('p',Model(lambda d:dict(groups=[group(['two'])],ignored=[])))
        rows=self.topics.list('p');self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['related'][0]['id'],rows[1]['id'])
        self.assertNotEqual(rows[0]['target'],rows[1]['target'])

    def test_targeted_recovery_does_not_wait_for_other_chat_backfill(self):
        self.kb.ingest(self.msg('old','退款接口规则：需要订单号',target='oldchat',timestamp='2020-01-01'))
        self.kb.ingest(self.msg('d','域名迁移规则：替换为 yekework.com',target='recovered'))
        model=Model(lambda d:dict(groups=[group(['d'])],ignored=[]))
        self.assertTrue(self.topics.update('p',model,target='recovered'))
        self.assertEqual(self.topics.list('p')[0]['target'],'recovered')
