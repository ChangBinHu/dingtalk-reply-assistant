import time
import unittest
from unittest.mock import Mock,patch
from assistant_app import analysis, action_rules
from tests.test_action_rules import message, rule
from tests.test_semantic_rules import row,Model


class RuleLatency(unittest.TestCase):
    def setUp(self):
        self.rules=[rule(capability='auto',project_id='')]

    def test_deadline_includes_waiting_for_slot(self):
        gate=analysis.InferenceGate()
        gate.active=gate.limit
        with patch.object(analysis,'_CODEX_SLOTS',gate),patch.object(action_rules,'RULE_SECONDS',.05),patch.object(analysis.Codex,'_complete') as cli:
            start=time.monotonic()
            d=action_rules.semantic_decide(message(),self.rules,[])
            self.assertLess(time.monotonic()-start,1)
            self.assertIn('超时',d['reason'])
            self.assertTrue(d['prepare_required'])
            self.assertNotIn('question_rule',d)
            cli.assert_not_called()
            self.assertEqual(gate.active,gate.limit)

    def test_no_nested_retries(self):
        m=Mock()
        m.complete.side_effect=analysis.TransientCodexError('超时')
        d=action_rules.semantic_decide(message(),self.rules,[],model=m)
        self.assertEqual(m.complete.call_count,1)
        self.assertEqual(d['mode'],'manual')

    def test_rule_limit_one_short_retry(self):
        gate=analysis.InferenceGate()
        with patch.object(analysis,'_CODEX_SLOTS',gate),patch.object(gate,'backoff',return_value=False),patch.object(analysis.Codex,'_complete',side_effect=analysis.RateLimited('429')) as cli:
            d=action_rules.semantic_decide(message(),self.rules,[])
            self.assertEqual(cli.call_count,2)
            self.assertEqual(gate.active,0)
            self.assertIn('限流',d['reason'])
            self.assertNotIn('auto_reply',d)

    def test_reuse_only_for_complete_readonly_preparation(self):
        r=dict(row(),business_write=True,self_contained=True)
        d=action_rules.semantic_decide(message(),self.rules,[],model=Model([r]))
        self.assertTrue(d['prepare_required'])
        self.assertTrue(d['reuse_goal'])
        model=Mock()
        analyzer=analysis.Analyzer(model)
        task=message(project_id='')
        config=dict(projects=[],_reuse_goal=True)
        context=[dict(conversation_context=dict(quotes=[],nearby=[]))]
        result=analyzer._analyze(task,config,context,[],dict(status='none'))
        self.assertEqual(result[1]['action_plan']['goal'],task['text'])
        model.complete.assert_not_called()
        model.complete.side_effect=RuntimeError('full planning')
        for state in ('ready','partial'):
            with self.assertRaisesRegex(RuntimeError,'full planning'):
                analyzer._analyze(task,config,context,[],dict(status=state))
        for extra in [dict(self_contained=False),dict(business_write=False)]:
            d=action_rules.semantic_decide(message(),self.rules,[],model=Model([dict(r,**extra)]))
            self.assertFalse(d.get('reuse_goal'))

    def test_throttled_explicit_request_only_gets_preparation(self):
        failing=Mock()
        failing.complete.side_effect=RuntimeError('HTTP 429')
        task=message(text='小助，审批服务配置story_chat')
        rules=[rule(capability='auto',project_id='',keywords=[])]
        d=action_rules.semantic_decide(task,rules,[],model=failing)
        self.assertTrue(d['local_preparation'])
        self.assertFalse(d.get('confirmed_write_request'))
        self.assertNotIn('question_rule',d)
        for text in ['小助，怎么审批配置item_x','不要审批配置item_x','审批服务配置story_chat吗','小助，审批这个','小助，审批配置item_x然后上线']:
            d=action_rules.semantic_decide(dict(task,text=text),rules,[],model=failing)
            self.assertFalse(d.get('local_preparation'),text)
        d=action_rules.semantic_decide(task,[dict(rules[0],mode='ignore')],[],model=failing)
        self.assertFalse(d.get('local_preparation'))

    def test_default_cli_preferences_and_explicit_model(self):
        with patch('assistant_app.local_codex.inference_defaults',return_value=('desktop','priority')),patch.object(analysis.Codex,'_complete',return_value=dict(rules=[row()])) as cli:
            for name in ('','custom'):
                client=analysis.Codex(name)
                client.routing=True
                client.complete('test',{})
                self.assertEqual(client._model_override,name or 'desktop')
                self.assertEqual(client._tier,'priority')

    def test_limited_service_routes_to_readonly_once(self):
        import tempfile
        from pathlib import Path
        from assistant_app.service import Service
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as tmp:
            s=Service(Path(tmp),sender=Mock())
            try:
                cfg=s.config.get()
                cfg.update(action_rules=[rule(capability='auto',project_id='',keywords=[])])
                t=s.store.ingest(message(text='小助，审批服务配置example_key'))
                context=dict(quotes=[],nearby=[],current=None)
                with patch.object(s.config,'get',return_value=cfg),patch.object(analysis,'load_context',return_value=(context,[])),patch.object(analysis,'conversation_images',return_value=nullcontext(([],dict(status='none',warnings=[])))),patch.object(analysis.Codex,'_complete',side_effect=analysis.RateLimited('HTTP 429')) as call,patch.object(analysis,'_CODEX_SLOTS',analysis.InferenceGate()) as gate,patch.object(gate,'backoff',return_value=False):
                    s.analyze_one(t,s.analyzer)
                done=s.store.get(t['id'])
                self.assertEqual(done['status'],'action_ready',done['error'])
                self.assertEqual(call.call_count,2)
                self.assertTrue(done['snapshot']['reused_rule_goal'])
                self.assertIn('模型判断规则',[e['stage'] for e in done['snapshot']['rule_timing']['events']])
                decision=done['snapshot']['rule_decision']
                self.assertTrue(decision['preparation_only'])
                self.assertFalse(any(decision.get(k) for k in ('op_approval','auto_reply','op_reply','question_rule')))
                s.sender.assert_not_called()
            finally:
                s.stop()
