import tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch, Mock
from assistant_app.service import Service
from assistant_app.store import Store, Conflict
from assistant_app.action_tasks import ActionRunner
from tests.test_action_rules import message


class DiscussionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.service = Service(Path(root.name), sender=Mock())
        self.addCleanup(self.service.stop)
        self.store = s = self.service.store
        self.tid = tid = s.ingest(message(source='sample'))['id']
        s.start_analysis(tid,'')
        plan = dict(goal='核对配置', workflow=dict(capability='context',instructions='核实',completion='给出方案'))
        t = s.finish_analysis(tid,dict(action_plan=plan),{})
        t = s.start_action(tid,t['version'],'',t['analysis'])
        self.t = s.finish_action(tid,t['version'],dict(blocked=True,summary='缺少配置名',reply='请提供配置名'))

    def test_rounds(self):
        model = Mock(tool_calls=[])
        t = self.t
        with patch('assistant_app.service.ActionRunner',lambda:ActionRunner(model)):
            for i, note in enumerate(['名称是支付回调','请只比较 base 环境']):
                model.complete.return_value = dict(summary='分析'+str(i),findings='已比较',blocked=not i,
                    reply='草稿'+str(i),evidence=[],edits=[],uncertainties=[],suggested_checks=[])
                self.service.start_action(self.tid,t['version'],'',followup=note)
                for _ in range(200):
                    t = self.store.get(self.tid)
                    if t['status']!='action_running':break
                    time.sleep(.01)
                self.assertEqual(t['draft'],'草稿'+str(i),t['error'])
                prompt = model.complete.call_args.args[0]
                for text in ('缺少配置名','名称是支付回调',note): self.assertIn(text,prompt)
                if i:self.assertIn('分析0',prompt)
        t = Store(self.store.path).get(self.tid)
        self.assertEqual([m['text'] for m in t['discussion'] if m['role']=='user'],['名称是支付回调','请只比较 base 环境'])
        self.assertEqual(t['status'],'action_done')
        self.assertNotIn('discussion',self.store.list()[0])
        self.assertFalse(t['reply_history'])
        self.service.sender.assert_not_called()

    def test_invalid_and_interrupted(self):
        for text in (' ',42,'x'*4001):
            with self.assertRaises(ValueError):self.service.start_action(self.tid,self.t['version'],'',followup=text)
        with self.assertRaises(Conflict):self.store.start_action(self.tid,1,'',self.t['analysis'],followup='过期')
        t=self.store.start_action(self.tid,self.t['version'],'',self.t['analysis'],followup='仅看支付')
        t=self.store.fail_action(self.tid,t['version'],'取消')
        self.assertEqual(t['discussion'][-1]['text'],'仅看支付')
        self.assertEqual(t['discussion'][0]['draft'],'请提供配置名')
        self.assertEqual(len(t['discussion']),2)

    def test_first_instruction_and_retry_keep_one_turn(self):
        s=self.store
        tid=s.ingest(message(key='first',source='sample'))['id']
        s.start_analysis(tid,'')
        plan=dict(goal='核对配置',missing=['环境'],workflow=dict(capability='context',instructions='核实',completion='给出方案'))
        t=s.finish_analysis(tid,dict(action_plan=plan),{})
        model=Mock(tool_calls=[])
        model.complete.side_effect=[RuntimeError('模拟失败'),dict(summary='核对完成',findings='已比较',blocked=False,
            reply='核对结果',evidence=[],edits=[],uncertainties=[],suggested_checks=[])]
        with patch('assistant_app.service.ActionRunner',lambda:ActionRunner(model)):
            for note,expected in [('只看 base 环境','action_failed'),(None,'action_done')]:
                self.service.start_action(tid,t['version'],'',followup=note)
                for _ in range(200):
                    t=s.get(tid)
                    if t['status']!='action_running' and tid not in self.service.action_jobs:break
                    time.sleep(.01)
                self.assertEqual(t['status'],expected)
                self.assertEqual([e['text'] for e in t['discussion']],['只看 base 环境'])
                self.assertIn('只看 base 环境',model.complete.call_args.args[0])
                self.assertEqual(t['analysis']['action_plan']['goal'],'核对配置')
        self.service.sender.assert_not_called()
