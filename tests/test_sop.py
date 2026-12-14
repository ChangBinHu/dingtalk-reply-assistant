import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from assistant_app.store import Store, Conflict
from assistant_app.sop import Library, summarize

DOC = dict(name='服务配置审批', scene='审核服务配置的变更申请', prerequisites='只读审核入口',
           steps='核对申请和版本', exceptions='无法定位时追问编号', completion='回读审批结果', reply='按回执简短回复')


class SOPTests(unittest.TestCase):
    def test_long_history_preview(self):
        model = Mock()
        model.complete.return_value = DOC
        task = dict(text='示例同事 请求审核',sender='示例同事',analysis={},action=dict(summary='未核实'),
                    discussion=[dict(role='user',text='先查审核入口')] +
                    [dict(role='assistant',result=dict(findings='长讨论'*600)) for _ in range(22)] +
                    [dict(role='failure',text='secret=bad'),dict(role='user',text='纠正为审核列表')])
        self.assertEqual(summarize(task,model),DOC)
        prompts = [a.args[0] for a in model.complete.call_args_list]
        self.assertGreater(len(prompts),1)
        self.assertIn('先查审核入口', prompts[0])
        self.assertIn('纠正为审核列表', prompts[-1])
        self.assertNotIn('示例同事',''.join(prompts))
        self.assertNotIn('secret=bad',''.join(prompts))
        summarize(task,model,DOC)
        self.assertIn('核对申请和版本',model.complete.call_args.args[0])

    def test_isolation_merge_and_match(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Library(Store(Path(d)/'tasks.db'))
            item = lib.save('a',DOC)
            self.assertEqual(lib.list('b'),[])
            self.assertEqual(lib.match('a','查询数据库进度'),[])
            self.assertEqual(lib.match('a','这个服务配置帮忙审批一下')[0],item)
            for doc in (dict(DOC,auto_reply=True),dict(DOC,steps='password=abc'),dict(DOC,name='')):
                with self.assertRaises(ValueError):lib.save('a',doc)
            with self.assertRaises(Conflict):lib.save('a',DOC)
            with self.assertRaises(Conflict):lib.save('b',DOC,item['id'],1)
            updated = lib.save('a',dict(DOC,steps='先核查'),item['id'],1)
            self.assertEqual(updated['version'],2)
            with self.assertRaises(Conflict):lib.delete('a',item['id'],1)
            lib.delete('a',item['id'],2)
            self.assertEqual(lib.list('a'),[])

    def test_reference_only_after_routing(self):
        from assistant_app.service import Service
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            sender = Mock()
            s = Service(Path(d),sender=sender)
            s.account_cache.get = Mock(return_value=dict(corp_id='corp',user_id='me'))
            s.sops.save('corp:me',DOC)
            t = s.sample('服务配置审批，帮忙核对一下')
            s.store.start_analysis(t['id'],'')
            plan = dict(goal='检查申请',title='服务配置审批',workflow=dict(
                capability='context',instructions='只读检查',completion='给出结果'))
            t = s.store.finish_analysis(t['id'],dict(action_plan=plan),{})
            with patch('assistant_app.service.Codex.complete',return_value=dict(
                    selection=1,confidence='high',evidence='服务配置审批')), patch(
                    'assistant_app.service.ActionRunner.run',return_value=dict(summary='完成核查')) as run:
                s.start_action(t['id'],t['version'],'')
                for _,thread in list(s.action_jobs.values()):
                    thread.join(5)
            self.assertTrue(run.called,s.store.get(t['id'])['error'])
            request = run.call_args.args[0]
            self.assertEqual(request['sop_reference'],DOC)
            self.assertEqual(request['analysis']['action_plan']['workflow'],plan['workflow'])
            self.assertFalse(request['analysis']['action_plan']['allow_patch'])
            sender.assert_not_called()
            t = s.store.get(t['id'])
            self.assertEqual(t['action']['sop_name'],DOC['name'])
            payload = dict(task=t['id'],taskVersion=t['version'])
            with patch('assistant_app.service.Codex') as model:
                model.return_value.complete.return_value=DOC
                self.assertEqual(len(s.sop_request('preview',payload)['similar']),1)
                self.assertEqual(len(s.sops.list('corp:me')),1)
                s.account_cache.get.return_value=dict(corp_id='corp',user_id='other')
                with self.assertRaises(Conflict):s.sop_request('preview',payload)

    def test_semantic_selection(self):
        with tempfile.TemporaryDirectory() as d:
            lib=Library(Store(Path(d)/'tasks.db'))
            item=lib.save('a',dict(DOC,name='后台服务配置审核与结果反馈'))
            model=Mock()
            model.complete.return_value=dict(selection=1,confidence='high',evidence='帮忙批一下')
            self.assertEqual(lib.select('a','这个设置帮忙批一下',model),item)
            for answer in [dict(selection=1,confidence='uncertain',evidence='设置'),
                           dict(selection=1,confidence='high',evidence='不存在'),{},None]:
                model.complete.return_value=answer
                self.assertIsNone(lib.select('a','设置是否生效',model))
            model.complete.side_effect=RuntimeError('offline')
            self.assertIsNone(lib.select('a',DOC['name'],model))

    def test_entrypoints(self):
        url='https://console.example.org/ui/#/orders/review'
        model=Mock()
        model.complete.return_value=DOC
        task=dict(text='检查申请',analysis={},discussion=[dict(role='user',text=url+' 这是审核地址'),
            dict(role='user',text='https://console.example.org/detail/123 https://console.example.org/login?token=abc')])
        doc=summarize(task,model)
        self.assertEqual(doc['entrances'],url)
        self.assertEqual(summarize(dict(task,discussion=[]),model,doc)['entrances'],url)
        from assistant_app.sop import validate
        for bad in ['https://x.org/a?token=x','https://u:p@x.org/list','https://x.org/detail/123','https://x.org/approve/submit']:
            with self.assertRaises(ValueError):validate(dict(DOC,entrances=bad))

    def test_conclusion_support(self):
        from assistant_app.business_evidence import verified
        model=Mock()
        model.complete.return_value=dict(supported=True,quotes=['审批状态：已通过'])
        for statement in ['审批通过','这个还没审批','已经上线','退款失败','配置尚未生效']:
            self.assertFalse(verified('检查',statement,[],model))
        self.assertFalse(verified('检查审批','审批通过',['发布状态：已发布'],model))
        self.assertTrue(verified('检查审批','审批通过',['审批状态：已通过'],model))
        model.complete.return_value=dict(supported=False,quotes=[])
        self.assertFalse(verified('检查审批','尚未审批',['状态未知'],model))

    def test_guard_preserves_question_but_not_assumption(self):
        from assistant_app.business_evidence import guard
        t=dict(text='确认进度',sop_reference=DOC)
        model=Mock()
        r=guard(t,dict(reply='还没审批。方便提供申请编号吗？'),[],model)
        self.assertTrue(r['unverified_status'])
        self.assertNotIn('还没审批',r['reply'])
        self.assertIn('申请编号',r['reply'])
        model.complete.return_value={'neutral':True}
        self.assertEqual(guard(t,dict(reply='当前状态还需确认。'),[],model)['reply'],'当前状态还需确认。')

    def test_observations_are_ephemeral(self):
        import json
        from assistant_app.analysis import collect_tool_events
        calls,observations=[],[]
        event=dict(type='item.completed',item=dict(type='mcp_tool_call',status='completed',
            result=dict(content=[dict(type='text',text='真实回执')]),tool='lookup',server='erp'))
        collect_tool_events([json.dumps(event)],calls,observations=observations)
        self.assertEqual(observations,['真实回执'])
        self.assertNotIn('真实回执',str(calls))
