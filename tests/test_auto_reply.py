import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime

from assistant_app.action_rules import validate_rules, semantic_decide
from assistant_app.service import Service
from tests.test_action_rules import rule, message
from tests.test_semantic_rules import Model, row


def opt(**kw):
    return rule(**dict(dict(auto_reply=True, continuous=True, handoff=True,
                            capability='context', project_id=''), **kw))


class AutoReply(unittest.TestCase):
    def test_validation(self):
        old = rule(capability='context', project_id='')
        validate_rules([old], [])
        self.assertFalse(old.get('auto_reply', True))
        validate_rules([opt(keywords=[])], [])
        for r in [opt(keywords=[],description=''), opt(mode='manual'), opt(auto_reply=False), opt(handoff=1)]:
            with self.assertRaises(ValueError):
                validate_rules([r], [])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = []
        self.result = dict(blocked=False, reply='按实付金额计算。', uncertainties=[], patch='', summary='已核对')
        self.s = s = Service(Path(tmp.name), sender=self.send)
        self.addCleanup(s.stop)
        s.account_cache.get = lambda *a, **k: dict(corp_id='corp',user_id='me')
        s.conversation_cache.get = lambda *a, **k: dict(url='dingtalk://chat?openConversationId=cid')
        s.analyzer.analyze = lambda *a: ('',dict(action_plan=dict(goal='检查退款', missing=[])),{})
        s.rule_planner = lambda t,r,p,*a,**k: semantic_decide(t,r,p,model=Model([
            dict(row(x['id']), evidence=t['text']) for x in r]))
        for key,value in [('auto_reply.Codex.complete',lambda *a:{'safe':True}),('own_open_id',lambda *a:'own'),('recent_reply_messages',self.timeline),
                          ('ActionRunner.run',lambda *a:self.result)]:
            mock = patch('assistant_app.service.'+key,value)
            mock.start()
            self.addCleanup(mock.stop)

    def send(self, task):
        self.out.append(task['draft'])
        if getattr(self,'fail_send',False):raise TimeoutError()
        return 'mock-receipt'

    def timeline(self,t):
        return [dict(conversationId='cid',senderId='peer',messageId=t['event_key'].split(':')[-1],
                     createTime=datetime.now().strftime('%Y-%m-%d %H:%M:%S'),text=t['text'])]

    def start(self, **kw):
        s=self.s
        s.config.save(dict(s.config.get(),private_mode='all',action_rules=[opt(**kw)]))
        s.worker=threading.Thread(target=s.work,daemon=True)
        s.worker.start()

    def inbound(self,key='m',**kw):
        s=self.s
        s.receive(message(key=key,sender_id='peer',**kw),'corp:me','own')
        for _ in range(400):
            t=s.store.list()[0]
            if t['status'] in ('sent','action_replied','send_unknown','action_blocked','action_done','action_failed') and not s.action_jobs:
                return t
            time.sleep(.01)
        self.fail(str(t))

    def test_delivery_followup_and_duplicate(self):
        self.start()
        self.assertEqual(self.inbound()['status'],'sent')
        self.inbound()
        self.assertEqual(len(self.out),1)
        t=self.inbound('b',text='那怎么算呢')
        self.assertEqual(t['status'],'sent')
        self.assertEqual(len(self.out),2)

    def test_unknown_never_retries(self):
        self.fail_send=True
        self.start()
        self.assertEqual(self.inbound()['status'],'send_unknown')
        self.inbound()
        self.assertEqual(len(self.out),1)

    def test_scope_requires_same_rule_account_and_private_sender(self):
        from assistant_app.auto_reply import progress_scope
        r=opt(progress_recipients=['peer'])
        t=message(snapshot={'incoming_sender':'peer'})
        validate_rules([r],[])
        self.assertTrue(progress_scope(t,[r],[r['id']]))
        for changes in [dict(kind='group'),dict(target='other'),dict(profile='other'),
                        dict(snapshot={'incoming_sender':'other'})]:
            self.assertFalse(progress_scope(dict(t,**changes),[r],[r['id']]))
        self.assertFalse(progress_scope(t,[r],['other']))
        for value in ['peer', ['*'],['']]:
            with self.assertRaises(ValueError):
                validate_rules([opt(progress_recipients=value)],[])

    def test_partial_reply_keeps_task_open_and_can_continue(self):
        self.start()
        self.result.update(blocked=True, findings='商品退回，入账日期未知', uncertainties=['入账日期未知'],
                           reply='商品已退回，入账日期还没确定。')
        with patch('assistant_app.auto_reply.Codex.complete',side_effect=[
                {'reply':'已退回，入账时间待确认。'},{'safe':True,'kind':'partial'}]):
            t=self.inbound()
        self.assertEqual(t['status'],'action_replied')
        self.assertEqual(self.out,['已退回，入账时间待确认。'])
        self.assertEqual(t['reply_history'][-1]['text'],self.out[0])
        self.assertEqual(t['snapshot']['automatic_delivery']['kind'],'partial')
        self.result.update(blocked=False,uncertainties=[],reply='按实付金额。')
        t=self.inbound('more',text='那怎么算呢')
        self.assertEqual(t['status'],'sent')
        self.assertEqual(t['snapshot']['previous_turn']['answer'],self.out[0])

    def test_live_incomplete_requires_evidence_or_pure_question(self):
        self.start()
        self.result.update(blocked=True, findings='缺少订单日期', uncertainties=['日期未知'], reply='要查哪天的订单？')
        with patch.object(self.s,'rule_planner',side_effect=lambda t,r,p,*a,**k:
                semantic_decide(t,r,p,model=Model([dict(row(),live_query=True)]))), patch(
                'assistant_app.auto_reply.Codex.complete',return_value={'safe':True,'kind':'clarification'}) as judge:
            self.assertEqual(self.inbound()['status'],'action_replied')
            self.result['reply']='已退款。'
            self.assertEqual(self.inbound('two')['status'],'action_blocked')
            judge.return_value={'safe':True,'kind':'partial'}
            self.assertEqual(self.inbound('three')['status'],'action_blocked')
            self.result['tool_calls']=[dict(server='orders',tool='get_order',success=True)]
            judge.return_value={'safe':False,'kind':'partial'}
            self.assertEqual(self.inbound('four')['status'],'action_blocked')
            self.assertEqual(len(self.out),1)

    def test_question_cannot_hide_failed_query_or_claim(self):
        from assistant_app.auto_reply import safe_answer
        task=dict(draft='已完成。还查什么？',kind='private',text='查进度',
                  action=dict(blocked=True,uncertainties=['项目未知']),snapshot={})
        with patch('assistant_app.auto_reply.Codex.complete',return_value={'safe':True,'kind':'clarification'}):
            self.assertFalse(safe_answer(task,''))
            task['draft']='要查哪个项目？'
            task['action']['tool_calls']=[dict(server='any',tool='read',success=False)]
            self.assertFalse(safe_answer(task,''))

    def test_disputed_operation_can_only_ask(self):
        self.start()
        self.result.update(blocked=True,preparation_only=True,reply='已经批准',findings='缺少申请编号',uncertainties=['缺少申请编号'])
        self.s.rule_planner=lambda t,r,p,*a,**kw:semantic_decide(t,r,p,model=Model([
            dict(row(match='uncertain'),question_match=True,business_write=True)]))
        with patch('assistant_app.auto_reply.Codex.complete',side_effect=[
                {'need':'record'},{'safe':True},{'need':'none'},{'need':'record'},{'safe':False}]):
            first=self.inbound()
            self.assertEqual(first['status'],'action_replied',first['error'])
            self.assertEqual(first['snapshot']['rule_decision']['rule_ids'],[])
            self.assertEqual(self.inbound('b')['status'],'action_blocked')
            self.assertEqual(self.inbound('c')['status'],'action_blocked')
        self.assertEqual(self.out,['方便发一下申请链接或编号吗？'])

    def test_blocked_transfers(self):
        self.result['blocked']=True
        self.start()
        self.assertIn('人工',self.inbound()['error'])
        self.assertFalse(self.out)

    def test_stale_account(self):
        self.start()
        def changed(t):
            self.s.config.save(dict(self.s.config.get(), action_rules=[]))
            return self.timeline(t)
        with patch('assistant_app.service.recent_reply_messages', changed):
            self.assertNotEqual(self.inbound()['status'],'sent')
        self.assertFalse(self.out)

    def test_expiry_sender_scope_and_exclusions(self):
        from assistant_app.auto_reply import previous_turn
        self.start()
        t=self.inbound()
        cfg=self.s.config.get()
        incoming=dict(t,id='next',text='那怎么算呢',created=t['updated']+20)
        with patch.object(self.s.store,'previous_live',return_value=t):
            def prior(item):
                return previous_turn(self.s.store,item,cfg['action_rules'],t['snapshot']['rule_decision']['revision'])
            self.assertEqual(prior(incoming)['rule'],'r')
            self.assertIsNone(prior(dict(incoming,created=t['updated']+601)))
            self.assertIsNone(prior(dict(incoming,snapshot=dict(incoming_sender='other'))))
            self.assertIsNone(prior(dict(incoming,text='无需处理')))
            self.assertIsNone(prior(dict(incoming,profile='corp:other')))
            self.assertIsNone(prior(dict(incoming,target='other')))

    def test_off_suppresses_handoff_alert(self):
        self.start(handoff=False)
        self.result['blocked']=True
        self.inbound()
        self.assertEqual(self.s.activity()['total'],0)
        self.assertFalse(self.out)

    def test_new_message_blocks_delivery(self):
        self.start()
        def later(t):
            return self.timeline(t)+[dict(conversationId='cid',senderId='own',messageId='n',
                       createTime='2099-01-02 00:00:00',text='已经回复')]
        with patch('assistant_app.service.recent_reply_messages',later):
            self.assertIn('人工',self.inbound()['error'])
        self.assertFalse(self.out)

    def test_changed_topic_veto(self):
        self.start()
        self.inbound()
        with patch('assistant_app.service.auto_reply.safe_answer',return_value=False):
            self.assertIn('人工',self.inbound('b',text='明天气温呢')['error'])
        self.assertEqual(len(self.out),1)

    def test_manual_reanalysis_never_sends(self):
        self.start()
        self.result['blocked']=True
        t=self.inbound()
        self.result['blocked']=False
        self.s.store.requeue(t['id'],t['version'],'')
        self.s.wake.set()
        self.assertEqual(self.inbound()['status'],'action_done')
        self.assertFalse(self.out)

    def test_fallback_draft_not_sent(self):
        self.start()
        self.result['fallback_reply']=True
        self.assertIn('人工',self.inbound()['error'])
        self.assertFalse(self.out)

    def test_listener_uses_bound_profile(self):
        s=self.s
        s.listen_enabled=True
        s.config.save(dict(s.config.get(),private_mode='all'))
        with patch('assistant_app.service.Listener') as listener, patch.object(s,'receive') as receive, \
                patch('assistant_app.service.identity',return_value=dict(corp_id='corp',user_id='me')):
            s.restart_listeners()
            s.manager.join(2)
            listener.call_args.args[2]('message')
            receive.assert_called_once_with('message','corp:me','own',contact='')

    def test_no_completed_status_while_checking(self):
        self.start()
        statuses=[]
        def check(t,model):
            statuses.append(self.s.store.get(t['id'])['status'])
            return True
        with patch('assistant_app.service.auto_reply.safe_answer', check):
            self.inbound()
        self.assertEqual(statuses,['action_running'])

    def test_disabled_listener_never_sends(self):
        self.start()
        self.s.config.save(dict(self.s.config.get(), private_mode='off'))
        self.inbound()
        self.assertFalse(self.out)

    def test_real_guard_rejects_secret_and_invalid_model_output(self):
        from assistant_app.auto_reply import safe_answer
        task=dict(draft='token=private',kind='private',text='小助查询',action={},snapshot={})
        with patch('assistant_app.auto_reply.Codex') as codex:
            self.assertFalse(safe_answer(task,''))
            codex.assert_not_called()
            task['draft']='普通回复'
            codex.return_value.complete.return_value={'safe':'true'}
            self.assertFalse(safe_answer(task,''))

    def test_live_query_requires_real_tool_evidence(self):
        self.start(capability='auto')
        with patch.object(self.s,'rule_planner',side_effect=lambda t,r,p,*a,**k:
                semantic_decide(t,r,p,model=Model([dict(row(),live_query=True)]))):
            for i,calls in enumerate([[],[dict(server='inventory',tool='list_mcp_resources',success=True)],
                                      [dict(server='inventory',tool='get_total',success=False)],
                                      [dict(server='inventory',tool='get_total',success=True)]]):
                self.result['tool_calls']=calls
                t=self.inbound(str(i))
                self.assertEqual(t['status']=='sent',i==3)
        self.assertEqual(len(self.out),1)

    def test_generic_tool_selection(self):
        with patch('assistant_app.local_codex.overview',return_value=dict(cli_available=True,
                servers=[dict(name='new_inventory',enabled=True),dict(name='hidden_mcp',enabled=False)],
                skills=[dict(name='inventory-guide',path='/secret/path')])):
            m=Model([dict(row(),live_query=True)])
            d=semantic_decide(message(),[opt(capability='auto')],[],model=m)
            self.assertTrue(d['live_query'])
            self.assertIn('new_inventory',m.calls[0])
            self.assertIn('inventory-guide',m.calls[0])
            self.assertNotIn('hidden_mcp',m.calls[0])
            self.assertNotIn('/secret/path',m.calls[0])

    def test_missing_filter_can_only_ask(self):
        self.start()
        self.s.analyzer.analyze=lambda *a: ('',dict(action_plan=dict(goal='查询',missing=['缺少版本'])),{})
        with patch('assistant_app.auto_reply.Codex.complete',side_effect=[{'question':'要查哪个版本？'},{'safe':True},
                                                                         {'question':'已经完成。'}]):
            self.assertEqual(self.inbound()['status'],'action_replied')
            self.assertEqual(self.inbound('next')['status'],'action_blocked')
        self.assertEqual(self.out,['要查哪个版本？'])

    def test_scenario_only_delivery_and_followup(self):
        self.start(keywords=[])
        self.assertEqual(self.inbound(text='退款怎么算？')['status'],'sent')
        t=self.inbound('next',text='那部分退呢？')
        self.assertEqual(t['snapshot']['previous_turn']['question'],'退款怎么算？')
        self.assertEqual(len(self.out),2)

    def test_scenario_only_needs_explicit_match(self):
        for match in ('no','uncertain'):
            d=semantic_decide(message(),[opt(keywords=[])],[],model=Model([row(match=match)]))
            self.assertEqual(d['mode'],'manual')
        m=Model([row()])
        d=semantic_decide(message(text='无需处理'),[opt(keywords=[])],[],model=m)
        self.assertEqual(d['mode'],'manual')
        self.assertFalse(m.calls)

    def test_answer_mode_delivery_is_read_only(self):
        self.start(mode='answer',auto_reply=False,continuous=False)
        task=self.inbound()
        self.assertEqual(task['status'],'sent')
        self.assertEqual(task['snapshot']['rule_decision']['mode'],'answer')
        self.assertFalse(task['analysis']['action_plan']['allow_patch'])
        self.assertEqual(len(self.out),1)

    def test_failure_feedback_uses_fixed_text_and_keeps_task(self):
        self.start()
        self.result.update(blocked=True,failed=True,reply='审批完成 secret=abc',findings='内部错误')
        task=self.inbound()
        self.assertEqual(task['status'],'action_replied')
        self.assertEqual(self.out,['这次没能处理完成，需要人工核实一下。'])
        self.assertEqual(task['snapshot']['automatic_delivery']['kind'],'feedback')
        self.assertNotIn('secret',task['reply_history'][-1]['text'])

    def test_runtime_failure_is_reported_without_raw_diagnostics(self):
        self.start()
        with patch('assistant_app.service.ActionRunner.run',side_effect=PermissionError('secret=abc')):
            task=self.inbound()
        self.assertEqual(task['status'],'action_replied')
        self.assertEqual(self.out,['这边没有所需的访问权限，暂时没法核实。'])

    def test_business_page_failure_needs_communication_permission(self):
        self.start()
        self.result.update(blocked=True,preparation_only=True,feedback='page',fallback_reply=True,reply='')
        for grant in [False,True]:
            self.s.rule_planner=lambda t,r,p,*a,**kw:semantic_decide(t,r,p,model=Model([
                dict(row(match='yes'),question_match=grant,business_write=True)]))
            t=self.inbound('event'+str(grant))
            self.assertEqual(t['status'],'action_replied' if grant else 'action_blocked')
        self.assertEqual(self.out,['页面暂时没能加载完整，还没核实到结果。'])

    def test_stale_feedback_is_not_sent(self):
        self.start()
        self.result.update(blocked=True,feedback='page',reply='')
        with patch.object(self.s,'latest_unanswered',return_value=False):
            self.assertEqual(self.inbound()['status'],'action_blocked')
        self.assertEqual(self.out,[])
