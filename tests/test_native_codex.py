import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
from assistant_app import local_codex as local


class NativeTests(unittest.TestCase):
    def test_desktop_keeps_page_and_goal(self):
        goal = '截图 https://pms.example.com/view?id=12&name=test'
        link = urlsplit(local.native_handoff(goal))
        self.assertEqual((link.scheme, link.netloc), ('codex', 'new'))
        self.assertEqual(parse_qs(link.query)['prompt'], [goal])
        for bad in ('', 'token=secret', 'codex://new', 'a'*2001):
            with self.assertRaises(ValueError):
                local.native_handoff(bad)

    def test_scope(self):
        rule=dict(id='r',mode='auto',enabled=True,capability='auto',instructions='截图',completion='核对结果')
        decision=dict(rule_ids=['r'],mode='auto',instructions='截图',completion='核对结果')
        for source,automatic,changes in [('sample',True,{}),('live',False,{}),('live',True,dict(mode='answer')),
                ('live',True,dict(preparation_only=True)),('live',True,dict(rule_ids=[])),('live',True,dict(instructions='篡改'))]:
            self.assertFalse(local.native_rule(source,automatic,dict(decision,**changes),[rule]))
        self.assertTrue(local.native_rule('live',True,decision,[rule]))

    def test_native_cli_flags(self):
        from assistant_app.analysis import Codex
        from pathlib import Path
        def inspect(args,**kwargs):
            self.assertEqual(args[:2],['/test/codex','exec'])
            for flag in ['--disable','--ignore-rules','--ignore-user-config','--sandbox','--enable','-c']:
                self.assertNotIn(flag,args)
            self.assertEqual(Path(kwargs['env']['CODEX_HOME']),local.home())
            raise RuntimeError('probe')
        with patch.object(local,'command',return_value='/test/codex'),patch('subprocess.Popen',side_effect=inspect):
            with self.assertRaisesRegex(RuntimeError,'probe'):
                Codex(native=True).complete('测试',{})

    def test_native_no_replay(self):
        from assistant_app.analysis import Codex,TransientCodexError,model_budget
        with patch.object(local,'command',return_value='/test/codex'),patch.object(Codex,'_complete',side_effect=TransientCodexError('断线')) as call:
            with self.assertRaises(TransientCodexError),model_budget(90,'测试'):
                Codex(native=True).complete('测试',{})
            self.assertEqual(call.call_count,1)

    def test_business_route(self):
        from tests.test_action_rules import rule,message
        from assistant_app.action_rules import semantic_decide
        from unittest.mock import Mock
        model=Mock()
        row=dict(id='r',match='yes',evidence='创建工单',business_write=True,authorized_operation=True,
                 operations=[dict(capability='context',project_id='')])
        model.complete.return_value=dict(rules=[row])
        r=rule(capability='auto',keywords=[],project_id='',instructions='按消息创建工单',description='创建工单')
        for mode,expected in [('answer','manual'),('auto','auto')]:
            result=semantic_decide(message(text='创建工单'),[dict(r,mode=mode)],[],model=model)
            self.assertEqual(result['mode'],expected)
        row['authorized_operation']=False
        self.assertTrue(semantic_decide(message(text='创建工单'),[r],[],model=model)['prepare_required'])

    def test_single_turn_including_url_and_multiple_operations(self):
        from assistant_app.action_tasks import ActionRunner
        from unittest.mock import Mock
        import json
        model=Mock(tool_calls=[],observations=[])
        model.complete.return_value=dict(blocked=False,summary='已核查',findings='核查结束',reply='已核查',
                                         evidence=[],edits=[],uncertainties=[],suggested_checks=[])
        runner=ActionRunner(model)
        runner.browser_pages=['*']
        runner.native_rule=dict(name='测试',instructions='检查页面和项目',completion='核对结果')
        ops=[dict(capability='context',project_id=''),dict(capability='inspect',project_id='p')]
        plan=dict(goal='核对',execution_mode='auto',workflow=dict(operations=ops,mode='auto'))
        task=dict(text='https://example.org/',source='live',analysis=dict(action_plan=plan),snapshot={})
        with patch('assistant_app.browser_review.review') as read:
            result=runner.run(task,[dict(id='p',path='/test',name='测试')])
            read.assert_not_called()
        self.assertFalse(result['blocked'])
        self.assertEqual(model.complete.call_count,1)
        self.assertIn(task['text'],model.complete.call_args.args[0])
        self.assertIn('/test',model.complete.call_args.args[0])
        for mode in ['answer','manual']:
            plan['workflow']['mode']=mode
            with self.assertRaises(ValueError):runner.run(task,None)
        self.assertEqual(model.complete.call_count,1)
