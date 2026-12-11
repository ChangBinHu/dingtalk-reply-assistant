import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.action_rules import decide,validate_rules
from assistant_app.action_tasks import ActionRunner
from assistant_app.config import validate_config
from assistant_app.service import Service
from assistant_app.store import Store
from tests.test_action_tasks import Model


def rule(**kwargs):
    return dict(dict(id='r',enabled=True,name='检查退款',description='同事请求检查退款计算',mode='auto',kind='private',target='peer',account='corp:me',keywords=['退款','检查'],exclude=['无需处理'],project_id='p',capability='inspect',instructions='检查退款计算',completion='给出代码证据，缺失则转人工'),**kwargs)
def message(**kwargs):
    return dict(dict(key='m',profile='corp:me',target='peer',kind='private',source='live',sender='同事',text='帮忙检查退款金额'),**kwargs)

class RuleTests(unittest.TestCase):
    def test_clear_conditions_and_account_scope(self):
        self.assertEqual(decide(message(),[rule()])['mode'],'auto')
        for change in [dict(profile='corp:other'),dict(target='other'),dict(kind='group'),dict(text='退款'),dict(text='检查退款，无需处理'),dict(source='sample')]:
            self.assertEqual(decide(message(**change),[rule()])['mode'],'manual')
        self.assertEqual(decide(message(),[rule(enabled=False)])['mode'],'manual')
    def test_conflicts_are_manual_not_order_dependent(self):
        for other in [rule(id='b',mode='ignore'),rule(id='b',mode='manual'),rule(id='b',project_id='other'),rule(id='b',capability='patch')]:
            for rules in [[rule(),other],[other,rule()]]:
                self.assertEqual(decide(message(),rules)['mode'],'manual')
        self.assertEqual(decide(message(),[rule(),rule(id='b')])['mode'],'auto')
    def test_config_rejects_broad_rules_and_permissions(self):
        for r in [rule(description=''),rule(capability='deploy'),rule(mode='send'),rule(mode='auto',project_id='missing')]:
            with self.assertRaises(ValueError):validate_rules([r],[])
        validate_rules([rule(mode='ignore',project_id='')],[])
        self.assertEqual(validate_config({})['action_rules'],[])
    def test_inspect_permission_drops_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'refund.py').write_text('def refund():\n    return 2\n')
            model=Model(dict(summary='检查完成',findings='返回2',blocked=False,uncertainties=[],evidence=[],edits=[dict(path='refund.py',before='return 2',after='return 1',reason='修改')],suggested_checks=[]))
            task=dict(text='检查refund',analysis=dict(action_plan=dict(goal='检查refund',keywords=['refund'],missing=[],allow_patch=False,execution_mode='auto')),snapshot={})
            result=ActionRunner(model).run(task,dict(path=tmp,name='测试',kind='code'))
            self.assertEqual(result['patch'],'');self.assertFalse(result['allow_patch'])
            self.assertEqual((root/'refund.py').read_text(),'def refund():\n    return 2\n')
    def test_workflow_validation_migration_and_conflicts(self):
        legacy=rule();legacy.pop('instructions');legacy.pop('completion')
        validate_rules([legacy],[]);self.assertFalse(legacy['enabled'])
        validate_rules([rule(capability='context',project_id='')],[])
        with self.assertRaises(ValueError):validate_rules([rule(capability='context',instructions='')],[])
        self.assertEqual(decide(message(),[rule(),rule(id='b',instructions='另一流程')])['mode'],'manual')

    def test_context_workflow_without_project_and_no_edits(self):
        model=Model(dict(summary='资料核对完成',findings='缺少测试结论',blocked=True,uncertainties=['测试结论'],evidence=[],edits=[],suggested_checks=[]))
        task=dict(text='审核上线材料',analysis=dict(action_plan=dict(goal='核对材料',missing=[],workflow=dict(capability='context',instructions='核对测试结果',completion='缺失转人工'))),snapshot={})
        result=ActionRunner(model).run(task,None)
        self.assertTrue(result['blocked']);self.assertEqual(result['patch'],'')
        task['analysis']['action_plan']['workflow']['capability']='external'
        with self.assertRaises(ValueError):ActionRunner(model).run(task,None)

    def test_local_documents_never_produce_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'release.md';path.write_text('发布检查：需要测试结论。')
            model=Model(dict(summary='检查完成',findings='需要测试结论',blocked=False,uncertainties=[],evidence=[dict(path='release.md',line=1,reason='发布检查要求')],edits=[dict(path='release.md',before='测试结论',after='无需测试',reason='不应应用')],suggested_checks=[]))
            task=dict(text='发布检查',analysis=dict(action_plan=dict(goal='发布检查',keywords=['发布'],missing=[],workflow=dict(capability='local',instructions='核对发布要求',completion='提供证据'))),snapshot={})
            result=ActionRunner(model).run(task,dict(path=tmp,name='知识',kind='knowledge'))
            self.assertEqual(result['patch'],'');self.assertEqual(path.read_text(),'发布检查：需要测试结论。')

    def test_restart_holds_pending_automation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/'tasks.db');task=store.ingest(message());store.start_analysis(task['id'],'p')
            task=store.finish_analysis(task['id'],dict(needs_reply=False,action_plan=dict(goal='检查',missing=[])),dict(rule_decision=dict(decide(message(),[rule()]),auto_pending=True)))
            self.assertIsNotNone(store.next_auto_action());store.recover();self.assertIsNone(store.next_auto_action())
            self.assertEqual(store.get(task['id'])['status'],'action_ready')

class RuleFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.calls=[];self.analysis_calls=[]
        test=self
        class Analyzer:
            def analyze(self,task,cfg,context):
                test.analysis_calls.append(task['id'])
                return 'p',dict(summary='待办',needs_reply=False,action_plan=dict(title='检查',goal='检查退款',missing=[],keywords=['refund'])),{}
        self.service=Service(self.root/'state',analyzer=Analyzer(),sender=lambda _:self.fail('must not send'))
        self.service.rule_planner=lambda task,rules,*a,**k:dict(decide(task,rules),operations=[dict(capability=rules[0]['capability'],project_id=rules[0]['project_id'])] if rules else [])
        self.project=dict(id='p',name='测试',path=str(self.root),description='',keywords=['refund'],kind='code')
        self.service.config.save(dict(self.service.config.get(),projects=[self.project]))
        self.service.account_cache.get=lambda *args,**kwargs:dict(corp_id='corp',user_id='me')
    def tearDown(self):self.service.stop();self.tmp.cleanup()
    def wait_for(self,task_id,status):
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            task=self.service.store.get(task_id)
            if task['status']==status:return task
            time.sleep(.01)
        self.fail(str(task))
    def start(self,rules):
        self.service.config.save(dict(self.service.config.get(),action_rules=rules))
        self.service.worker=threading.Thread(target=self.service.work,daemon=True);self.service.worker.start()
    def test_ignore_does_not_call_model(self):
        task=self.service.store.ingest(message());self.start([rule(mode='ignore')])
        done=self.wait_for(task['id'],'dismissed');self.assertEqual(self.analysis_calls,[])
        self.assertEqual(done['snapshot']['rule_decision']['mode'],'ignore')
    def test_auto_runs_but_manual_fallback_does_not(self):
        test=self
        class Runner:
            def run(self,task,*args):test.calls.append(task);return dict(blocked=False,summary='检查完成',reply='检查结果',patch='')
            def cancel(self):pass
        with patch('assistant_app.service.ActionRunner',Runner):
            task=self.service.store.ingest(message());self.start([rule()]);self.wait_for(task['id'],'action_done')
        self.assertEqual(len(self.calls),1);self.assertFalse(self.calls[0]['analysis']['action_plan']['allow_patch'])
        task=self.service.store.ingest(message(key='other',text='另一个待办'));self.service.wake.set();self.wait_for(task['id'],'action_ready')
        self.assertEqual(len(self.calls),1)
    def test_auto_context_requires_no_project(self):
        calls=[]
        class Runner:
            def run(self,task,project,*args):
                calls.append((task,project));return dict(blocked=False,summary='核对完成',patch='')
            def cancel(self):pass
        with patch('assistant_app.service.ActionRunner',Runner):
            task=self.service.store.ingest(message());self.start([rule(capability='context',project_id='')]);self.wait_for(task['id'],'action_done')
        self.assertIsNone(calls[0][1]);self.assertEqual(calls[0][0]['analysis']['action_plan']['workflow']['instructions'],'检查退款计算')
        self.assertFalse(calls[0][0]['analysis']['action_plan']['allow_patch'])

    def test_rule_change_holds_pending(self):
        rules=[rule()];self.service.config.save(dict(self.service.config.get(),action_rules=rules))
        task=self.service.store.ingest(message());self.service.store.start_analysis(task['id'],'p')
        task=self.service.store.finish_analysis(task['id'],dict(needs_reply=False,action_plan=dict(goal='检查退款',missing=[])),dict(rule_decision=dict(decide(task,rules),auto_pending=True)))
        self.service.config.save(dict(self.service.config.get(),action_rules=[]))
        self.service.dispatch_auto_action()
        saved=self.service.store.get(task['id']);self.assertFalse(saved['snapshot']['rule_decision']['auto_pending'])
        self.assertEqual(saved['status'],'action_ready')
    def test_account_change_holds_pending(self):
        rules=[rule()];self.service.config.save(dict(self.service.config.get(),action_rules=rules))
        task=self.service.store.ingest(message());self.service.store.start_analysis(task['id'],'p')
        task=self.service.store.finish_analysis(task['id'],dict(needs_reply=False,action_plan=dict(goal='检查退款',missing=[])),dict(rule_decision=dict(decide(task,rules),auto_pending=True)))
        self.service.account_cache.get=lambda *a,**k:dict(corp_id='corp',user_id='other')
        with patch('assistant_app.service.ActionRunner') as runner:
            self.service.dispatch_auto_action();runner.assert_not_called()
        saved=self.service.store.get(task['id'])
        self.assertEqual(saved['status'],'action_ready');self.assertFalse(saved['snapshot']['rule_decision']['auto_pending'])
    def test_binding_enabled_rule_requires_verified_account(self):
        cfg=dict(self.service.config.get(),action_rules=[rule(account='')])
        bound=self.service.bind_action_rules(cfg);self.assertEqual(bound['action_rules'][0]['account'],'corp:me')
        self.service.account_cache.get=lambda *a,**k:{}
        with self.assertRaises(ValueError):self.service.bind_action_rules(cfg)
