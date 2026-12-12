import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from assistant_app.action_rules import trial_decision, revalidate, fingerprint
from assistant_app.action_tasks import ActionRunner

class JointRead(unittest.TestCase):
    def test_joint_trial_revalidated(self):
        plan=dict(goal='对比', missing=[])
        task=dict(source='sample',text='核对',project_id='a',snapshot=dict(trial_mode='joint'),analysis=dict(action_plan=plan))
        projects=[dict(id='a',kind='code')]
        d=trial_decision(task,dict(revision=fingerprint([])),plan,'joint','a',projects)
        self.assertEqual([x['capability'] for x in d.get('operations',[])],['context','inspect'])
        revalidate(task,[],projects,d)
        d['operations'][1]['capability']='patch'
        with self.assertRaises(ValueError):revalidate(task,[],projects,d)

    def test_replan_sample(self):
        task=dict(source='sample',text='查环境',discussion=[dict(role='user',text='核对源码')],
                  analysis=dict(action_plan=dict(goal='查询',workflow=dict(trial=True,revision=fingerprint([])))))
        with patch('assistant_app.action_tasks.Codex') as model:
            model.return_value.complete.return_value=dict(operations=[dict(capability='inspect',project_id='a')],instructions='检查',completion='核对',missing=[])
            updated,p=ActionRunner().replan(task,None,[dict(id='a')],[],'')
            self.assertEqual(p,dict(id='a'))
            self.assertFalse(updated['analysis']['action_plan']['allow_patch'])

    def test_linked_types_and_large_source(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'handler.go').write_text('// filler\n'*3000+'func Lookup(req dto.Input) {}')
            (root/'dto.go').write_text('type Input struct { Key string }')
            (root/'secret.go').write_text('type Input struct {} // password=forbidden')
            class Model:
                def complete(self,prompt,schema):
                    self.prompt=prompt
                    return dict(summary='ok',findings='',blocked=False,edits=[],uncertainties=[],suggested_checks=[])
            model=Model()
            task=dict(text='Lookup',snapshot={},analysis=dict(action_plan=dict(goal='Lookup',workflow=dict(capability='inspect'))))
            result=ActionRunner(model).run(task,dict(name='demo',path=temp))
            self.assertFalse(result['blocked'])
            self.assertIn('type Input struct',model.prompt)
            self.assertNotIn('forbidden',model.prompt)

    def test_independent_reads_even_when_one_blocked(self):
        import threading
        barrier=threading.Barrier(2,timeout=2)
        class Runner(ActionRunner):
            def _run(self,task,project,*args):
                if isinstance(project,list):
                    return super()._run(task,project,*args)
                barrier.wait()
                return dict(blocked=project is None,findings='local' if project else 'remote',project_name='one')
        operations=[dict(capability='context',project_id=''),dict(capability='inspect',project_id='a')]
        task=dict(text='核对',analysis=dict(action_plan=dict(goal='核对',workflow=dict(operations=operations))))
        result=Runner().run(task,[dict(id='a')])
        self.assertTrue(result['blocked'])
        self.assertIn('local',result['findings'])

    def test_browser_snapshot_timeout_retries_read_only(self):
        from assistant_app import browser_review as b
        url='https://example.org/a'
        with patch.object(b,'status',return_value={'installed':True}), patch.object(b,'Session') as session, patch.object(b,'check_page'), patch.object(b,'extract',return_value='ok'),patch.object(b.time,'sleep'):
            call=session.return_value.__enter__.return_value.call
            call.side_effect=['opened',b.BrowserError('连接超时'),'snapshot']
            self.assertEqual(b.review(url),'ok')
            self.assertEqual([x.args[0] for x in call.call_args_list],['browser_tabs','browser_snapshot','browser_snapshot'])

    def test_short_key_is_not_prefix(self):
        from assistant_app.linked_sources import linked_sources
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'noise.go').write_text('type Task struct {}')
            (root/'real.go').write_text('type Config struct { Job Consumer `yaml:"job"` }')
            texts=linked_sources(root.resolve(),[],['JOB'],lambda:False)
            self.assertIn('real.go',texts)

    def test_config_schema_only(self):
        from assistant_app.linked_sources import linked_sources
        with TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            (root/'conf').mkdir()
            (root/'conf/config.go').write_text('package conf\ntype Job struct {\n Name string `yaml:"name"` // private\n}\ntype Config struct {\n Job Job `yaml:"job"`\n}\nconst value="forbidden"')
            texts=linked_sources(root,[],['job'],lambda:False)
            self.assertIn('yaml:"job"',texts.get('conf/config.go',''))
            self.assertNotIn('forbidden',str(texts))
            self.assertNotIn('private',str(texts))

    def test_manual_trial_records_safe_plan_without_execution(self):
        from assistant_app.analysis import Analyzer
        class Model:
            def complete(self,*args):
                return dict(trial_mode='manual',manual_advice='先核对变更与回滚方案，未执行。',needs_action=True,action_goal='发布',action_missing=[])
        _,a,s=Analyzer(Model()).analyze(dict(source='sample',project_id='',text='发布'),dict(projects=[]),[])
        self.assertIn('回滚',a['analysis'])
        self.assertEqual(s['trial_mode'],'manual')

    def test_partial_and_merge_failure_preserve_evidence(self):
        class Runner(ActionRunner):
            def _run(self,task,project,*args):
                if isinstance(project,list):
                    return super()._run(task,project,*args)
                if project:
                    raise TimeoutError('password=do-not-log')
                return dict(summary='已查到排期',findings='仍有两项',reply='还有两项',blocked=False,
                            handling_plan=['确认排期'],tool_calls=[dict(tool='list',success=True)])
        ops=[dict(capability='context',project_id=''),dict(capability='inspect',project_id='a')]
        task=dict(text='是否完成',analysis=dict(action_plan=dict(goal='核对',workflow=dict(operations=ops))))
        with patch.object(Runner,'complete',return_value=dict(summary='部分核实',reply='还有两项，代码没核实',blocked=False,handling_plan=['补查'])) as merge:
            for offline in (False,True):
                if offline:merge.side_effect=RuntimeError('password=do-not-log')
                result=Runner().run(task,[dict(id='a')])
                self.assertTrue(result['blocked'])
                self.assertEqual(result['fallback_reply'],offline)
                self.assertIn('两项',result['reply'])
                self.assertIn('超时',result['findings'])
                self.assertNotIn('do-not-log',str(result))
                self.assertTrue(result['handling_plan'])
                self.assertEqual(len(result['tool_calls']),1)
            self.assertEqual(merge.call_count,2)

    def test_go_route_and_aliased_transitive_types(self):
        from assistant_app.linked_sources import linked_sources
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            for folder in ['ctl','types','shared','router']:
                (root/folder).mkdir()
            (root/'ctl/action.go').write_text('package ctl\nimport arg "demo/types"\nfunc Show(in arg.OrderReq) {}')
            (root/'types/order.go').write_text('package types\nimport "demo/shared"\ntype OrderReq struct { shared.Common }')
            (root/'shared/request.go').write_text('package shared\ntype Common struct { ID int }')
            (root/'router/routes.go').write_text('package router\nfunc routes() { g.GET("/show", ctl.Show) }')
            (root/'router/main.go').write_text('package router\nfunc Register() { routes() }')
            texts=linked_sources(root,[dict(path='ctl/action.go',start=1,end=3)],['Show'],lambda:False)
            for rel in ('types/order.go','shared/request.go','router/routes.go','router/main.go'):
                self.assertIn(rel,texts)

    def test_bad_line_cannot_erase_other_verified_references(self):
        class Model:
            def complete(self,*args):
                return dict(summary='已核对',findings='证据',blocked=False,edits=[],uncertainties=[],suggested_checks=[],
                            evidence=[dict(path='a.go',line=n,reason='核对') for n in (1,300)])
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'a.go').write_text('func Lookup() {}')
            runner=ActionRunner(Model())
            runner.branch='inspect'
            task=dict(text='Lookup',snapshot={},analysis=dict(action_plan=dict(goal='Lookup',workflow=dict(capability='inspect'))))
            result=runner.run(task,dict(name='demo',path=tmp))
            self.assertTrue(result['blocked'])
            self.assertEqual([r['line'] for r in result['evidence']],[1])
            self.assertTrue(result['uncertainties'])

    def test_supplement_only_with_new_local_evidence(self):
        class Model:
            count=0
            def complete(self,prompt,schema):
                self.count+=1
                missing='other.go' not in prompt
                return dict(summary='缺材料' if missing else '核实了',findings='检查完成',blocked=missing,
                            uncertainties=['需查 ExtraHandler'] if missing else [],suggested_checks=[],edits=[],
                            evidence=[dict(path='a.go' if missing else 'other.go',line=1,reason='定义')])
        with TemporaryDirectory() as tmp:
            (Path(tmp)/'a.go').write_text('func Lookup() {}')
            (Path(tmp)/'other.go').write_text('func ExtraHandler() {}')
            runner=ActionRunner(Model())
            runner.branch='inspect'
            task=dict(text='Lookup',snapshot={},analysis=dict(action_plan=dict(goal='Lookup',workflow=dict(capability='inspect'))))
            result=runner.run(task,dict(name='demo',path=tmp))
            self.assertEqual(runner.model.count,2)
            self.assertFalse(result['blocked'])
            self.assertEqual(result['evidence'][0]['path'],'other.go')
