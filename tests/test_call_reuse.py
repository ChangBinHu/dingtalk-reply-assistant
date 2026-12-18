import unittest,time,threading,tempfile
from pathlib import Path
from unittest.mock import patch,Mock
from assistant_app import analysis,action_rules
from tests.test_action_rules import message,rule
from tests.test_semantic_rules import Model,row

class Reuse(unittest.TestCase):
    def test_route(self):
        def decide(**kw):
            return action_rules.semantic_decide(message(**kw),[rule(capability='auto',project_id='')],[],
                model=Model([dict(row(),business_write=False,self_contained=True)]))
        self.assertTrue(decide().get('reuse_query'))
        self.assertFalse(decide(previous_turn={'rule':'r'}).get('reuse_query'))
        self.assertFalse(decide(snapshot={'batch':[message()]}).get('reuse_query'))

    def test_pacing(self):
        gate=analysis.InferenceGate()
        stop=threading.Event()
        self.assertTrue(gate.acquire(stop,pace=True))
        gate.release('limited')
        with analysis.model_budget(.04,'限流'):
            with self.assertRaisesRegex(RuntimeError,'超时'):
                gate.acquire(stop,pace=True)
        self.assertFalse(gate.active)
        self.assertFalse(gate.waiting)

    def test_session(self):
        from assistant_app.codex_sessions import Sessions
        cache=Sessions()
        sid='11111111-1111-4111-8111-111111111111'
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            file=home/'sessions'/('rollout-test-'+sid+'.jsonl')
            file.parent.mkdir()
            file.write_bytes(b'{}')
            cache.save('a',home,sid)
            file.unlink()
            self.assertIsNone(cache.restore('b',home))
            self.assertEqual(cache.restore('a',home),sid)
            self.assertEqual(file.read_bytes(),b'{}')
            with patch('time.monotonic',return_value=time.monotonic()+3601):
                self.assertIsNone(cache.restore('a',home))

    def test_actual_dispatch_and_followup(self):
        self.check_dispatch(False)

    def test_native_dispatch(self):
        self.check_dispatch(True)

    def check_dispatch(self,native):
        from assistant_app.service import Service,rule_fingerprint
        from contextlib import nullcontext
        import io,json,uuid
        starts=[]
        prompts=[]
        def spawn(args,**kw):
            home=Path(kw['env']['CODEX_HOME'])
            if native:
                self.assertNotIn('--disable',args)
                self.assertNotIn('--sandbox',args)
                self.assertEqual(str(home),root)
            starts.append('resume' in args)
            sid=args[args.index('resume')+1] if starts[-1] else str(uuid.uuid4())
            file=home/'sessions'/('rollout-test-'+sid+'.jsonl')
            self.assertEqual(file.exists(),starts[-1])
            file.parent.mkdir(exist_ok=True)
            file.write_text('{}')
            result=dict(summary='测试',findings='测试内容',blocked=False,uncertainties=[],suggested_checks=[],edits=[],evidence=[],reply='你好')
            Path(args[args.index('--output-last-message')+1]).write_text(json.dumps(result))
            proc=Mock(stdout=io.StringIO(json.dumps(dict(type='thread.started',thread_id=sid))),returncode=0)
            proc.communicate.side_effect=lambda text,timeout:(prompts.append(text),'')
            return proc

        with tempfile.TemporaryDirectory() as root:
            s=Service(Path(root),sender=Mock())
            r=rule(capability='auto',project_id='',continuous=False)
            cfg=dict(s.config.get(),private_mode='all',browser_pages=[],action_rules=[r])
            s.config.get=Mock(return_value=cfg)
            s.account_cache.get=Mock(return_value=dict(corp_id='corp',user_id='me'))
            s.sops.select=Mock(return_value=None)
            s.rule_planner=lambda t,rules,projects,*args,**kw:action_rules.semantic_decide(
                t,rules,projects,model=Model([dict(row(),self_contained=True,business_write=False)]))
            t=s.store.ingest(message(),inbound=dict(incoming_sender='peer',incoming_revision=rule_fingerprint([r])))
            ctx=(dict(quotes=[],nearby=[],current=None),[])
            images=([],dict(status='none',warnings=[]))
            def finish():
                for _ in range(400):
                    if not s.action_jobs:break
                    time.sleep(.01)
                current=s.store.get(t['id'])
                self.assertEqual(current['status'],'action_done',current['error'])
                return current
            with patch('assistant_app.analysis.load_context',return_value=ctx),patch('assistant_app.analysis.conversation_images',return_value=nullcontext(images)),patch('assistant_app.action_tasks.load_context',return_value=ctx),patch('assistant_app.action_tasks.conversation_images',return_value=nullcontext(images)),patch('assistant_app.local_codex.command',return_value='/test/codex',side_effect=None if native else ValueError),patch('assistant_app.local_codex.home',return_value=Path(root)),patch('assistant_app.analysis.codex_environment',return_value={'CODEX_HOME':root}),patch('assistant_app.analysis.subprocess.Popen',spawn):
                s.analyze_one(t,s.analyzer)
                self.assertTrue(s.store.get(t['id'])['snapshot'].get('reused_rule_goal'))
                s.dispatch_auto_action()
                current=finish()
                if native:
                    self.assertTrue(current['analysis']['action_plan']['native_execution'])
                    self.assertEqual(starts,[False])
                    self.assertIn('机主授权',prompts[0])
                    s.sender.assert_not_called()
                    return
                for followup in ['请展开说明','再举一个例子']:
                    s.start_action(t['id'],current['version'],'',followup=followup)
                    current=finish()
                    cfg['browser_pages']=['*']
                self.assertEqual(starts,[False,True,False])
                self.assertLess(len(prompts[1]),len(prompts[0]))
                s.sender.assert_not_called()

    def test_cooldown_from_response(self):
        e=analysis.codex_failure('HTTP 429\nRetry-After: 18')
        self.assertEqual(e.retry_after,18)
        self.assertEqual(analysis.codex_failure('HTTP 429\nRetry-After: 999999').retry_after,120)
        self.assertEqual(analysis.codex_failure('HTTP 429').retry_after,0)
        gate=analysis.InferenceGate()
        with patch.object(analysis,'_CODEX_SLOTS',gate),patch.object(analysis.Codex,'_complete',side_effect=e):
            with analysis.model_budget(1,'验证'):
                with self.assertRaisesRegex(RuntimeError,'限流'):
                    analysis.Codex().complete('test',{})
            self.assertEqual(gate.active,0)
            self.assertGreater(gate.cooldown-time.monotonic(),16)
