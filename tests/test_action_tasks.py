import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.action_tasks import ActionRunner
from assistant_app.analysis import Analyzer
from assistant_app.service import Service
from assistant_app.store import Store,Conflict

class Model:
    def __init__(self,result,callback=None):self.result=result;self.callback=callback;self.calls=0
    def complete(self,*args):
        self.calls+=1
        if self.callback:self.callback()
        return self.result

class ActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.code=self.root/'code';self.code.mkdir()
        (self.code/'refund.py').write_text('def refund(amount):\n    return amount * 2\n')
        self.project=dict(id='p',name='退款服务',path=str(self.code),kind='code',description='',keywords=['refund'])
        self.plan=dict(title='检查退款金额',goal='检查refund金额计算并修复重复乘2',missing=[],keywords=['refund'])
        self.store=Store(self.root/'tasks.db')
    def tearDown(self):self.tmp.cleanup()
    def task(self,source='sample'):
        task=self.store.ingest(dict(key='1',kind='private',target='peer',sender='同事',text='帮我检查退款金额并修复',source=source,profile='corp:me'))
        self.store.start_analysis(task['id'],'p')
        return self.store.finish_analysis(task['id'],dict(action_plan=self.plan,needs_reply=False,reply=''),{})
    def result(self,**changes):
        return dict(dict(summary='发现退款金额重复计算',findings='refund函数返回金额乘2',blocked=False,uncertainties=[],
                    evidence=[dict(path='refund.py',line=2,reason='金额乘2')],
                    edits=[dict(path='refund.py',before='return amount * 2',after='return amount',reason='使用原金额')],suggested_checks=['运行退款业务测试']),**changes)
    def test_recognition_waits_without_code_inspection(self):
        result=dict(intent='question',project_id='p',confidence=1,keywords=['refund'],needs_action=True,action_title='检查退款',action_goal='核对金额',action_missing=[])
        model=Model(result)
        with patch('assistant_app.analysis.collect_evidence') as collect:
            output=Analyzer(model).analyze(dict(source='sample',project_id='',text='请修复refund'),dict(projects=[self.project]),[])
        collect.assert_not_called();self.assertEqual(model.calls,1)
        self.assertEqual(output[1]['action_plan']['goal'],'核对金额')
    def test_patch_is_valid_and_original_unchanged(self):
        task=self.task();before=(self.code/'refund.py').read_bytes()
        result=ActionRunner(Model(self.result())).run(task,self.project)
        self.assertIn('-    return amount * 2',result['patch'])
        self.assertIn('+    return amount',result['patch'])
        self.assertEqual((self.code/'refund.py').read_bytes(),before)
        self.assertIn('Python语法',result['checks'][0])
        import subprocess
        subprocess.run(['git','apply','--check','-'],input=result['patch'],text=True,cwd=self.code,check=True,capture_output=True)
    def test_no_final_newline_patch(self):
        (self.code/'refund.py').write_text('def refund(amount):\n    return amount * 2')
        result=ActionRunner(Model(self.result())).run(self.task(),self.project)
        import subprocess
        subprocess.run(['git','apply','--check','-'],input=result['patch'],text=True,cwd=self.code,check=True,capture_output=True)
    def test_invalid_path_stale_source_and_syntax_are_rejected(self):
        task=self.task()
        for edit in [dict(path='../escape.py',before='x',after='y'),dict(path='refund.py',before='not present',after='x'),dict(path='refund.py',before='return amount * 2',after='return (')]:
            with self.assertRaises((ValueError,SyntaxError)):
                ActionRunner(Model(self.result(edits=[edit]))).run(task,self.project)
        with self.assertRaisesRegex(ValueError,'源码发生变化'):
            ActionRunner(Model(self.result(),lambda:(self.code/'refund.py').write_text('changed'))).run(task,self.project)
    def test_missing_goal_does_not_call_model(self):
        task=self.task();task['analysis']['action_plan']['missing']=['接口不明']
        model=Model(self.result());result=ActionRunner(model).run(task,self.project)
        self.assertTrue(result['blocked']);self.assertEqual(model.calls,0)
    def test_symlink_and_sensitive_files_not_read(self):
        (self.code/'refund.py').unlink();external=self.root/'outside.py';external.write_text('def refund(): return 1')
        (self.code/'refund.py').symlink_to(external)
        model=Model(self.result());result=ActionRunner(model).run(self.task(),self.project)
        self.assertTrue(result['blocked']);self.assertEqual(model.calls,0)
    def test_version_restart_and_send_confirmation(self):
        task=self.task(source='live');self.assertEqual(task['status'],'action_ready')
        with self.assertRaises(Conflict):self.store.claim_send(task['id'],task['version'],True)
        running=self.store.start_action(task['id'],task['version'],'p',task['analysis'])
        with self.assertRaises(Conflict):self.store.start_action(task['id'],task['version'],'p',task['analysis'])
        self.store.recover();failed=self.store.get(task['id']);self.assertEqual(failed['status'],'action_failed')
        with self.assertRaises(Conflict):self.store.finish_action(task['id'],running['version'],{})
        running=self.store.start_action(task['id'],failed['version'],'p',task['analysis'])
        done=self.store.finish_action(task['id'],running['version'],dict(blocked=False,summary='检查结束',reply='已整理建议'))
        with self.assertRaises(Conflict):self.store.claim_send(task['id'],done['version'],False)
        self.assertEqual(self.store.claim_send(task['id'],done['version'],True)['status'],'sending')
    def test_click_only_single_job_cancel_and_no_send(self):
        entered=threading.Event();release=threading.Event()
        class Runner:
            def run(inner,*args):entered.set();release.wait(3);return dict(blocked=False,summary='完成',reply='检查结果')
            def cancel(inner):release.set()
        service=Service(self.root/'state',sender=lambda _:self.fail('must not send'))
        service.config.save(dict(service.config.get(),projects=[self.project]))
        task=service.store.ingest(dict(key='x',kind='private',target='peer',sender='同事',text='请检查',source='sample',profile=''))
        service.store.start_analysis(task['id'],'p');task=service.store.finish_analysis(task['id'],dict(action_plan=self.plan,needs_reply=False,reply=''),{})
        self.assertFalse(entered.is_set())
        with patch('assistant_app.service.ActionRunner',Runner):
            running=service.start_action(task['id'],task['version'],'p',self.plan['goal'])
            self.assertTrue(entered.wait(1))
            with self.assertRaises(Conflict):service.start_action(task['id'],task['version'],'p',self.plan['goal'])
            thread=service.action_jobs[task['id']][1]
            service.cancel_action(task['id'],running['version']);thread.join(3)
        self.assertEqual(service.store.get(task['id'])['status'],'action_failed');service.stop()

    def test_parallel_trials_limit_cancel_and_refill(self):
        from assistant_app.action_rules import trial_decision, fingerprint
        service=Service(self.root/'parallel',sender=lambda _:self.fail('must not send'))
        tasks=[]
        for i in range(5):
            task=service.store.ingest(dict(key=str(i),kind='private',target='local-sample',sender='试运行',text=str(i),source='sample',profile=''))
            plan=dict(goal='只读查询',missing=[])
            decision=trial_decision(task,dict(revision=fingerprint([])),plan,'tools','',[])
            decision['auto_pending']=True
            plan['workflow']=decision
            service.store.start_analysis(task['id'],'')
            tasks.append(service.store.finish_analysis(task['id'],dict(action_plan=plan,needs_reply=False),dict(trial_mode='tools',rule_decision=decision)))
        entered={t['id']:threading.Event() for t in tasks}
        class Runner:
            def __init__(self): self.release=threading.Event()
            def run(self,task,*args):
                entered[task['id']].set()
                self.release.wait(5)
                return dict(blocked=False,summary=task['text'],reply='草稿')
            def cancel(self):self.release.set()
        try:
            with patch('assistant_app.service.ActionRunner',Runner):
                first=tasks[0]
                active=service.start_action(first['id'],first['version'],'')
                service.dispatch_auto_action()
                self.assertEqual(len(service.action_jobs),4)
                for key in service.action_jobs:self.assertTrue(entered[key].wait(1))
                pending=service.store.next_auto_action()
                self.assertIsNotNone(pending)
                thread=service.action_jobs[first['id']][1]
                service.cancel_action(first['id'],active['version'])
                thread.join(2)
                self.assertEqual(service.store.get(first['id'])['status'],'action_failed')
                self.assertEqual(len(service.action_jobs),3)
                service.dispatch_auto_action()
                self.assertTrue(entered[pending['id']].wait(1))
                jobs=list(service.action_jobs.values())
                for runner,thread in jobs:runner.release.set()
                for runner,thread in jobs:thread.join(2)
                for t in tasks[1:]:
                    self.assertEqual(service.store.get(t['id'])['action']['summary'],t['text'])
                self.assertFalse(service.action_jobs)
        finally:service.stop()

    def test_account_switch_blocks_start(self):
        service=Service(self.root/'state')
        service.config.save(dict(service.config.get(),projects=[self.project]))
        task=service.store.ingest(dict(key='x',kind='private',target='peer',sender='同事',text='请检查',source='live',profile='corp:me'))
        service.store.start_analysis(task['id'],'p');task=service.store.finish_analysis(task['id'],dict(action_plan=self.plan,needs_reply=False),{})
        with patch.object(service.account_cache,'get',return_value=dict(corp_id='corp',user_id='other')):
            with self.assertRaisesRegex(Conflict,'账号已变化'):service.start_action(task['id'],task['version'],'p',self.plan['goal'])
        self.assertEqual(service.store.get(task['id'])['status'],'action_ready');service.stop()

    def test_blocked_drops_model_edits_and_does_not_claim_reply(self):
        result=ActionRunner(Model(self.result(blocked=True,uncertainties=['缺少复现条件']))).run(self.task(),self.project)
        self.assertTrue(result['blocked']);self.assertEqual(result['patch'],'');self.assertEqual(result['reply'],'')
    def test_sensitive_file_is_not_given_to_model(self):
        (self.code/'refund.py').write_text('password = "hidden"\ndef refund(): return 2\n')
        model=Model(self.result());result=ActionRunner(model).run(self.task(),self.project)
        self.assertTrue(result['blocked']);self.assertEqual(model.calls,0)
