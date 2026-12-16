import unittest
from unittest.mock import Mock,patch
from assistant_app import op_approval as op

ID='CM12345678'
URL=op.PREFIX+ID
PAGE='''- button "你好 test"
- rowheader "工单编号"
- cell "CM12345678"
- rowheader "工单状态"
- cell "待审批"
- rowheader "执行方式"
- cell "手动执行"
- rowheader "工单类型"
- cell "上线单"
- rowheader "变更内容"
- cell "测试服务 v2"
- button "审批通过" [ref=e9]'''
def snap(body):
    return '- Page URL: '+URL+'\n### Snapshot\n```yaml\n'+body+'\n```'

class Approval(unittest.TestCase):
    def test_target(self):
        self.assertEqual(op.order('小助,'+URL+' 帮我审批上线单'),ID)
        for text in ['不要审批 '+URL,URL+'?a=1',URL+' '+URL,URL.replace('op.', 'bad.'),URL+' 审批并发布']:
            self.assertFalse(op.order(text))
    @patch('assistant_app.op_approval.time.sleep')
    def test_exact_click(self,_):
        s=Mock()
        s.call.side_effect=[snap(PAGE),snap(PAGE),'',snap(PAGE.replace('待审批','已通过'))]
        reserve=Mock()
        self.assertTrue(op.execute(s,ID,reserve,"test"))
        reserve.assert_called_once()
        self.assertEqual([a.args for a in s.call.call_args_list if a.args[0]=='browser_click'],[('browser_click',{'target':'e9'})])
    @patch('assistant_app.op_approval.time.sleep')
    def test_refuse(self,_):
        for bad in [PAGE+'\nNetwork Error',PAGE.replace(ID,'CM12345679'),PAGE.replace('手动','自动'),PAGE.replace('待审批','已通过'),PAGE.replace('审批通过','通过并上线'),PAGE.replace('v2','v3'),PAGE+'\n- button "审批通过" [ref=e10]']:
            s=Mock()
            s.call.side_effect=[snap(PAGE),snap(bad)]
            reserve=Mock()
            with self.assertRaises(ValueError):op.execute(s,ID,reserve,"test")
            reserve.assert_not_called()

    def test_permission_is_separate(self):
        import time
        from assistant_app.action_rules import validate_rules,semantic_decide,fingerprint
        from tests.test_action_rules import rule,message
        r=rule(op_account='test',capability='context',project_id='',keywords=['审批'],instructions='审批上线单')
        rules=validate_rules([r],[])
        task=dict(message(text='小助,'+URL+' 帮我审批上线单'),created=time.time(),snapshot={'incoming_sender':'peer'})
        cfg=dict(action_rules=rules,browser_pages=['*'],private_mode='all')
        m=Mock()
        row=dict(id='r',match='yes',evidence='审批',business_write=True,question_match=False,operations=[])
        m.complete.return_value=dict(rules=[row])
        d=semantic_decide(task,rules,[],model=m)
        self.assertEqual(op.authorized(task,cfg,d),(ID,'test'))
        self.assertFalse(d.get('auto_reply'))
        for change in [dict(source='sample'),dict(kind='group'),dict(target='other'),dict(created=0),dict(snapshot={})]:
            self.assertFalse(op.authorized(dict(task,**change),cfg,d))
        self.assertFalse(op.authorized(task,dict(cfg,browser_pages=[]),d))
        self.assertFalse(op.authorized(task,dict(cfg,action_rules=[]),d))
        with self.assertRaises(ValueError):validate_rules([dict(r,target='')],[])
        m.complete.return_value=dict(rules=[row,dict(row,id='x',match='uncertain')])
        self.assertNotIn('approval_rule',semantic_decide(task,[r,dict(r,id='x')],[],model=m))

    def test_gateway_scope(self):
        from assistant_app.browser_review import allowed_origins
        self.assertEqual(allowed_origins(URL),'https://op.yukework.com;https://cgw.op.yukework.com')
        for url in ['https://op.yukework.com/','https://other.example.com/','https://op.yukework.com.bad.test/']:
            self.assertNotIn(';',allowed_origins(url))

    def test_approval_workflow_and_replay(self):
        from tests.test_action_rules import RuleFlowTests,rule,message
        from assistant_app.action_rules import semantic_decide,fingerprint
        case=RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        r=rule(op_account='test',capability='auto',project_id='',keywords=['审批'],instructions='审批上线单')
        service.config.save(dict(service.config.get(),action_rules=[r],browser_pages=['*'],private_mode='all'))
        rules=service.config.get()['action_rules']
        model=Mock()
        model.complete.return_value=dict(rules=[dict(id='r',match='yes',evidence='审批',business_write=True,question_match=False,operations=[])])
        service.rule_planner=lambda task,rules,projects,*a,**kw:semantic_decide(task,rules,projects,model=model)
        def add(key):
            return service.store.ingest(message(key=key,text='小助,'+URL+' 帮我审批上线单'),inbound=dict(incoming_sender='peer',incoming_revision=fingerprint(rules)))['id']
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock:
            clock.sleep.return_value=None
            s=ctor.return_value.__enter__.return_value
            s.call.side_effect=[snap(PAGE)]*3+['',snap(PAGE.replace('待审批','已通过'))]+[snap(PAGE)]*3
            first=add('first')
            case.start(rules)
            result=case.wait_for(first,'action_done')
            second=add('second')
            service.wake.set()
            case.wait_for(second,'action_blocked')
            self.assertEqual(sum(a.args[0]=='browser_click' for a in s.call.call_args_list),1)
            self.assertNotIn('--allowed-origins',ctor.call_args.args[0])
            self.assertFalse(result['snapshot']['rule_decision'].get('preparation_only'))

    def test_detail_excerpt(self):
        body='- rowheader "管控单ID"\n- cell "'+ID+'"\n'+'x'*15000+'\n- text: 发单审批\n- text: 已审批\n- cell "研发复核"\n- generic: 审批通过\n- cell "2026-12-15 17:25:46"'
        self.assertIn('审批通过',op.browser.excerpt(body,ID))

    @patch('assistant_app.op_approval.time.sleep')
    def test_control_order(self,_):
        body=PAGE.replace('工单编号','管控单ID').replace('上线单','容器-上线单').replace('- button "审批通过"', '''- rowheader "发单人"
- cell "example"
- rowheader "创建时间"
- cell "2026-12-15 17:10:00"
- text: 发单审批
- text: 待审批
- cell "研发复核"
- button "审批通过"''')
        done=body.replace('待审批','已审批').replace('- button "审批通过" [ref=e9]','- generic: 审批通过')
        for bad in [done,body.replace('手动执行','未知'),body.replace('你好 test','你好 someone'),body.replace('研发复核','发布'),body+'\n- text: 已审批']:
            s=Mock()
            s.call.return_value=snap(bad)
            reserve=Mock()
            with self.assertRaises(ValueError):op.execute(s,ID,reserve,'test')
            reserve.assert_not_called()
        for after,expected in [(done,True),(body,False)]:
            s=Mock()
            s.call.side_effect=[snap(body),snap(body),'']+[snap(after)]*4
            self.assertEqual(op.execute(s,ID,Mock(),'test'),expected)
            self.assertEqual(sum(a.args[0]=='browser_click' for a in s.call.call_args_list),1)

    def test_all_private_approval_and_verified_reply(self):
        from tests.test_action_rules import RuleFlowTests,rule,message
        from assistant_app.action_rules import validate_rules,fingerprint
        case=RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        service.sender=Mock(return_value='sample-receipt')
        r=rule(op_account='test',op_all_private=True,op_reply=True,target='',capability='auto',project_id='',keywords=['审批'],instructions='审批上线单')
        for change in [dict(kind='all'),dict(kind='group'),dict(target='peer'),dict(op_all_private=False),dict(op_reply='yes')]:
            with self.assertRaises(ValueError):validate_rules([dict(r,**change)],[])
        service.config.save(dict(service.config.get(),action_rules=[r,rule(id='generic',target='',keywords=['小助'])],browser_pages=['*'],private_mode='all'))
        rules=service.config.get()['action_rules']
        t=message(target='new-peer',text='小助，'+URL+' 帮我审批上线单')
        inbound=dict(incoming_sender='new-peer',incoming_revision=fingerprint(rules))
        task=service.store.ingest(t,inbound=inbound)
        cfg=service.config.get()
        for change in [dict(source='sample'),dict(kind='group'),dict(target='other'),dict(text='不要审批上线单'+URL),dict(version=2)]:
            self.assertFalse(op.private_workflow(dict(task,**change),cfg))
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock,patch.object(service,'latest_unanswered',return_value=True):
            clock.sleep.return_value=None
            s=ctor.return_value.__enter__.return_value
            s.call.side_effect=[snap(PAGE)]*3+['',snap(PAGE.replace('待审批','已通过'))]
            case.start(rules)
            result=case.wait_for(task['id'],'sent')
            self.assertEqual(result['draft'],'done')
            self.assertEqual(result['snapshot']['automatic_delivery']['kind'],'op_approval')
            self.assertEqual(service.sender.call_args.args[0]['target'],'new-peer')
            dup=service.store.ingest(dict(t,key='another'),inbound=inbound)
            s.call.side_effect=[snap(PAGE)]*3
            service.wake.set()
            case.wait_for(dup['id'],'action_blocked')
            service.sender.assert_called_once()

    def test_feedback_without_clicking_or_sending(self):
        from tests.test_action_rules import RuleFlowTests,rule,message
        from assistant_app.action_rules import fingerprint
        from datetime import datetime
        case=RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        service.sender=Mock(return_value='mock-only')
        service.conversation_cache.get=lambda *a,**kw:dict(url='dingtalk://chat?openConversationId=local')
        r=rule(op_account='test',op_all_private=True,op_reply=True,target='',capability='auto',project_id='',keywords=['审批'])
        service.config.save(dict(service.config.get(),action_rules=[r],browser_pages=['*'],private_mode='all'))
        rules=service.config.get()['action_rules']
        inbound=dict(incoming_sender='peer',incoming_revision=fingerprint(rules))
        def timeline(t):
            return [dict(conversationId='local',messageId=t['event_key'].split(':')[-1],senderId='peer',
                         text=t['text'],createTime=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))]
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock,patch('assistant_app.service.own_open_id',return_value='own'),patch('assistant_app.service.recent_reply_messages',timeline):
            clock.sleep.return_value=None
            s=ctor.return_value.__enter__.return_value
            case.start(rules)
            for i,(body,expected,status) in enumerate([
                (PAGE.replace('执行方式','审批方式'),'需要人工确认','action_replied'),
                (PAGE.replace('审批通过','通过并发布'),'需要人工确认','action_replied'),
                ('- alert: Network Error','页面暂时没能加载完整','action_replied'),
                ('- alert: 无权限','没有所需的访问权限','action_replied'),
                (PAGE.replace('待审批','已通过'),'已经审批通过','sent')]):
                s.call.return_value=snap(body)
                t=service.store.ingest(message(key=str(i),text='小助,'+URL+' 帮我审批上线单'),inbound=inbound)
                service.wake.set()
                case.wait_for(t['id'],status)
                self.assertIn(expected,service.sender.call_args.args[0]['draft'])
            self.assertEqual(service.sender.call_count,5)
            self.assertFalse(any(c.args[0]=='browser_click' for c in s.call.call_args_list))
