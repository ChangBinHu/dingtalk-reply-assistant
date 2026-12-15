import json
import unittest
from unittest.mock import patch

from assistant_app.analysis import collect_tool_events
from assistant_app.action_rules import trial_decision, revalidate, fingerprint
from assistant_app.action_tasks import ActionRunner


class TrialToolsTests(unittest.TestCase):
    def test_events_only_store_timing_and_status(self):
        calls = []
        item = dict(type='mcp_tool_call', id='a', server='demo', tool='read', arguments={'token':'private'})
        events = [dict(type='item.started',item=item),
                  dict(type='item.completed',item=dict(item,status='completed',result={'isError':True,'content':'private'}))]
        with patch('assistant_app.analysis.time.monotonic',side_effect=[3,3.125]):
            collect_tool_events(map(json.dumps,events),calls)
        self.assertEqual(calls,[dict(server='demo',tool='read',success=False,elapsed_ms=125)])

    def test_sample_tools_are_project_free_and_rechecked(self):
        plan=dict(goal='查询进度',missing=[])
        task=dict(source='sample',text='查询 sprint_planner MCP',analysis=dict(action_plan=plan),
                  snapshot=dict(trial_mode='tools'),project_id='')
        base=dict(revision=fingerprint([]), mode='manual')
        d=trial_decision(task,base,plan,'tools','wrong',[])
        self.assertEqual(d['project_id'],'')
        self.assertEqual(revalidate(task,[],[],d)['capability'],'context')
        for change in [dict(auto_reply=True),dict(op_approval=True),dict(capability='patch'),dict(project_id='wrong'),dict(instructions='改写')]:
            with self.assertRaises(ValueError):revalidate(task,[],[],dict(d,**change))
        self.assertEqual(trial_decision(task,base,plan,'manual','',[]),base)
        self.assertEqual(trial_decision(task,base,dict(plan,missing=['版本']),'tools','',[]),base)
        plan.update(workflow=d,allow_patch=False)
        class Fake:
            tool_calls=[dict(server='other',success=True)]
            def complete(self,*args):
                return dict(summary='猜测完成',findings='无',blocked=False,uncertainties=[],edits=[],evidence=[],suggested_checks=[])
        self.assertTrue(ActionRunner(Fake()).run(task,None)['blocked'])

    def test_legacy_yapi_limits_and_alias(self):
        from assistant_app.local_codex import restrict_legacy_yapi
        original=dict(command='npx',args=['-y','yapi-auto-mcp','--stdio'],
                      disabled_tools=['yapi_get_categories'])
        server=dict(tools={'yapi_list_projects':dict(approval_mode='prompt')},default_tools_approval_mode='writes')
        restrict_legacy_yapi('yapi-mcp',server,original)
        self.assertEqual(set(server['enabled_tools']),{'yapi_search_apis','yapi_get_api_desc','yapi_list_projects'})
        self.assertEqual(server['tools']['yapi_list_projects']['approval_mode'],'prompt')
        self.assertEqual(server['tools']['yapi_get_api_desc']['approval_mode'],'approve')
        other={}
        restrict_legacy_yapi('yapi-mcp',other,dict(original,args=['-y','unknown','--stdio']))
        self.assertEqual(other,{})
        task=dict(text='通过 YApi MCP 查询接口',analysis=dict(action_plan=dict(goal='查接口',workflow=dict(trial=True,capability='context'))),snapshot={})
        class Fake:
            tool_calls=[dict(server='yapi-mcp',tool='yapi_get_api_desc',success=True)]
            def complete(self,*args):
                return dict(summary='查到详情',findings='已核实',blocked=False,uncertainties=[],edits=[],evidence=[],suggested_checks=[])
        self.assertFalse(ActionRunner(Fake()).run(task,None)['blocked'])
        Fake.tool_calls[0]['tool']='list_mcp_resources'
        self.assertTrue(ActionRunner(Fake()).run(task,None)['blocked'])
