import json
import unittest
from unittest.mock import Mock, patch
from assistant_app import analysis
from assistant_app.action_tasks import ActionRunner
from assistant_app.action_rules import fingerprint


class FeedbackTests(unittest.TestCase):
    def test_event_error_and_redaction(self):
        failures=[]
        analysis.collect_tool_events([json.dumps(dict(type='turn.failed',error=dict(message='503 Service Unavailable token=xyz')))],[],failures)
        self.assertIsInstance(failures[-1],analysis.TransientCodexError)
        self.assertNotIn('xyz',str(failures))
        for msg in ('401 Unauthorized','insufficient_quota 429','invalid schema','403 forbidden','unexpected error'):
            self.assertNotIsInstance(analysis.codex_failure(msg),analysis.TransientCodexError)

    def test_model_retry_bounded(self):
        runner=ActionRunner()
        runner.active=Mock(tool_calls=[])
        runner.active.complete.side_effect=analysis.codex_failure('connection reset by peer')
        with patch.object(runner.stop_retry,'wait',return_value=False) as wait:
            with self.assertRaisesRegex(RuntimeError,'2 次'):runner.complete('x',{})
            self.assertEqual(wait.call_count,2)
            self.assertEqual(runner.active.complete.call_count,3)
        runner.active.complete.side_effect=analysis.codex_failure('401 unauthorized')
        with self.assertRaisesRegex(RuntimeError,'登录'):runner.complete('x',{})
        self.assertEqual(runner.active.complete.call_count,4)

    def test_cancel_and_success(self):
        runner=ActionRunner()
        runner.active=Mock(tool_calls=[])
        runner.active.complete.side_effect=[analysis.codex_failure('HTTP 502'),{'ok':True}]
        with patch.object(runner.stop_retry,'wait',return_value=False):
            self.assertEqual(runner.complete('x',{}),{'ok':True})
        runner.active.complete.side_effect=analysis.codex_failure('HTTP 502')
        with patch.object(runner.stop_retry,'wait',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'取消'):runner.complete('x',{})
        self.assertEqual(runner.active.complete.call_count,3)

    def test_replan_only_unmatched_readonly(self):
        runner=ActionRunner()
        workflow=dict(default_action=True,no_rule_match=True,preparation_only=True,revision=fingerprint([]))
        plan=dict(goal='核对',workflow=workflow,original_goal='核对配置')
        task=dict(source='live',text='配置',discussion=[dict(role='user',text='请检查代码')],analysis=dict(action_plan=plan))
        projects=[dict(id='demo',name='项目',kind='code')]
        with patch('assistant_app.action_tasks.Codex') as model:
            response=dict(operations=[dict(capability='inspect',project_id='demo')],instructions='检查代码',completion='核对',missing=[])
            model.return_value.complete.return_value=response
            updated,project=runner.replan(task,None,projects,[],'')
            self.assertEqual(project,projects[0])
            self.assertFalse(updated['analysis']['action_plan']['allow_patch'])
            self.assertIn('请检查代码',model.return_value.complete.call_args.args[0])
            response['operations'][0]['capability']='patch'
            self.assertEqual(runner.replan(task,None,projects,[],''),(task,None))
            workflow['prepare_required']=True
            self.assertEqual(runner.replan(task,None,projects,[],''),(task,None))
            self.assertEqual(model.return_value.complete.call_count,2)

    def test_started_tool_never_retried(self):
        import threading
        runner=ActionRunner()
        runner.active=Mock(tool_calls=[],tool_started=threading.Event())
        event=dict(type='item.started',item=dict(id='one',type='mcp_tool_call'))
        analysis.collect_tool_events([json.dumps(event)],[],[],runner.active.tool_started)
        runner.active.complete.side_effect=analysis.codex_failure('503')
        with self.assertRaisesRegex(RuntimeError,'工具已启动'):runner.complete('x',{})
        self.assertEqual(runner.active.complete.call_count,1)

    def test_live_trace_only_contains_safe_events(self):
        runner=ActionRunner()
        item=dict(id='secret-id',type='mcp_tool_call',server='docs',tool='search',arguments={'token':'secret'})
        events=[dict(type='item.started',item=item),
                dict(type='item.completed',item=dict(item,status='completed',result={'content':'secret'}))]
        analysis.collect_tool_events(map(json.dumps,events),[],on_progress=runner.record)
        trace=runner.trace()
        self.assertIn('docs / search',json.dumps(trace))
        self.assertNotIn('secret',json.dumps(trace))
        self.assertIn('完成',trace[-2]['label'])
        self.assertEqual(trace[-1]['label'],runner.progress)
        self.assertTrue(all(e['at']>0 for e in trace))
        for i in range(200):runner.record(str(i))
        self.assertLessEqual(len(runner.trace()),100)
        self.assertEqual(runner.trace()[-1]['label'],'199')
        self.assertNotEqual(trace[-1]['label'],'199')
