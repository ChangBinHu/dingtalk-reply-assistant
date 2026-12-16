import unittest
from unittest.mock import Mock,patch
from tests import test_action_rules as fixtures
from tests.test_op_approval import op,URL,ID,PAGE,snap


class Intent(unittest.TestCase):
    def test_semantics_require_positive_evidence(self):
        model=Mock()
        for phrase in ('帮忙审核','配置上线麻烦审批下','小助，这张工单帮我审核一下，谢谢'):
            model.complete.return_value={'intent':'approve','evidence':phrase}
            self.assertEqual(op.request_intent(URL+' '+phrase,{},model),'approve')
        self.assertEqual(model.complete.call_count,3)
        for phrase in ('配置上线','别审批','请审核下再发布','他让我审批','审批了吗','如果通过测试就审批','不要审批上线单','帮忙审核风险','审批并上线'):
            self.assertNotEqual(op.request_intent(URL+' '+phrase,{},model),'approve')
        self.assertEqual(model.complete.call_count,3)
        model.complete.return_value={'intent':'uncertain','evidence':'帮忙审核'}
        self.assertNotEqual(op.request_intent(URL+' 帮忙审核',{},model),'approve')
        model.complete.side_effect=RuntimeError()
        self.assertNotEqual(op.request_intent(URL+' 帮忙审核',{},model),'approve')

    def test_link(self):
        self.assertEqual(op.link_number('@同事 '+URL+' 配置上线'),ID)
        for text in [URL+' '+URL, URL+'?a=1',URL+' https://example.org','https://other.org/'+URL,URL+'x']:
            self.assertFalse(op.link_number(text))

    def test_unclear_never_clicks(self):
        case=fixtures.RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        r=fixtures.rule(op_account='test',op_all_private=True,op_reply=True,target='',capability='auto',project_id='',keywords=['op.yukework.com'],instructions='审批上线单')
        service.config.save(dict(service.config.get(),private_mode='all',browser_pages=['*'],action_rules=[r]))
        rules=service.config.get()['action_rules']
        text='@同事 '+URL+' 配置上线'
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock,patch.object(op,'process') as process:
            clock.sleep.return_value=None
            call=ctor.return_value.__enter__.return_value.call
            call.return_value=snap(PAGE)
            case.start(rules)
            live=service.store.ingest(fixtures.message(text=text),inbound=dict(incoming_sender='peer',incoming_revision=op.fingerprint(rules)))
            service.wake.set()
            for task in (live,service.sample(text)):
                done=case.wait_for(task['id'],'action_blocked')
                self.assertIn('需要我审批',done['draft'])
                self.assertFalse(done['snapshot']['rule_decision'].get('op_approval'))
            process.assert_not_called()
            self.assertEqual({c.args[0] for c in call.call_args_list},{'browser_tabs','browser_snapshot'})

    def test_scope_requires_group_grant_and_direct_mention(self):
        import time
        from assistant_app.dingtalk import AT,GROUP_ALL,parse_event
        from assistant_app.action_rules import validate_rules
        r=fixtures.rule(op_account='test',op_group_mentions=True,kind='all',target='',capability='auto',project_id='',keywords=['op.yukework.com'])
        rules=validate_rules([r],[])
        cfg=dict(action_rules=rules,listen_at=True,private_mode='all',browser_pages=['*'])
        text='@同事 '+URL+' 帮我审批上线单'
        event=dict(type=AT,conversation_id='group',sender_open_dingtalk_id='peer',message_id='m',content=text)
        self.assertTrue(parse_event(event)['direct_mention'])
        self.assertFalse(parse_event(dict(event,type=GROUP_ALL,content='@所有人 '+text)).get('direct_mention'))
        inbound=dict(incoming_sender='peer',direct_mention=True,incoming_revision=op.fingerprint(rules))
        task=dict(fixtures.message(text=text,kind='group',target='group'),snapshot=inbound,created=time.time(),version=1)
        d=op.order_workflow(task,cfg)
        self.assertTrue(d['op_approval'])
        self.assertEqual(op.authorized(task,cfg,d),(ID,'test'))
        for change in [dict(snapshot=dict(inbound,direct_mention=False)),dict(text='@所有人 '+text),dict(source='sample'),dict(target='')]:
            self.assertFalse(op.authorized(dict(task,**change),cfg,d))
        self.assertFalse(op.authorized(task,dict(cfg,listen_at=False),d))
        private=dict(task,kind='private',target='peer',text=URL+' 帮我审批上线单')
        self.assertTrue(op.order_workflow(private,cfg)['op_approval'])

    def test_group_complete_flow_with_fake_browser_and_sender(self):
        self.run_group(' 帮忙审核',PAGE,'done',1)

    def test_link_without_command(self):
        self.run_group('',PAGE,'done',1)

    def test_link_feedback(self):
        for page,reason in [(PAGE.replace('执行方式','字段缺失'),'手动执行'),
                            (PAGE.replace('审批通过','不通过'),'审批按钮'),
                            (PAGE.replace('手动执行','自动发布'),'自动发布'),
                            (PAGE.replace('你好 test','你好 someone'),'账号'),
                            (PAGE.replace('待审批','已通过'),'已经审批通过')]:
            with self.subTest(reason=reason):
                self.run_group('',page,reason,0)

    def test_bare_link_scope(self):
        import time
        from assistant_app.action_rules import validate_rules
        rule=fixtures.rule(kind='all',target='',op_account='test',op_group_mentions=True,op_link_only=True,op_reply=True,capability='auto',project_id='',keywords=['op.yukework.com'])
        for bad in [dict(op_reply=False),dict(kind='private',op_group_mentions=False,op_all_private=True),dict(op_link_only='true')]:
            with self.assertRaises(ValueError):validate_rules([dict(rule,**bad)],[])
        def run(text,kind='group',direct=True,allow=True):
            rules=validate_rules([dict(rule,op_link_only=allow)],[])
            snap=dict(incoming_sender='peer',direct_mention=direct,incoming_revision=op.fingerprint(rules))
            task=dict(fixtures.message(text=text,kind=kind,target='peer'),snapshot=snap,version=1,created=time.time())
            cfg=dict(action_rules=rules,listen_at=True,private_mode='all',browser_pages=['*'])
            return (op.order_workflow(task,cfg) or {}).get('op_approval',False)
        self.assertTrue(run(URL+' @同事'))
        self.assertFalse(run('@同事 '+URL,allow=False))
        self.assertFalse(run(URL,kind='private'))
        self.assertFalse(run('@同事 '+URL,direct=False))
        for text in ['@同事 '+URL+' 暂缓','@所有人 '+URL,'@同事 @别人 '+URL,'@同事 '+URL+' '+URL,'@同事 '+URL+' 只查看','@同事 '+URL+'?a=1']:
            self.assertFalse(run(text))

    def run_group(self,suffix,page,expected,clicks):
        from assistant_app.dingtalk import AT,parse_event
        case=fixtures.RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        r=fixtures.rule(op_account='test',op_group_mentions=True,op_reply=True,op_link_only=True,kind='all',target='',capability='auto',project_id='',keywords=['op.yukework.com'])
        service.config.save(dict(service.config.get(),listen_at=True,browser_pages=['*'],action_rules=[r]))
        msg=parse_event(dict(type=AT,conversation_id='group',sender_open_dingtalk_id='peer',message_id='m',content='@同事 '+URL+suffix))
        from datetime import datetime
        messages=[dict(conversationId='group',senderId='peer',messageId='m',text=msg['text'],createTime=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))]
        service.conversation_cache.get=lambda *a,**k:dict(url='dingtalk://chat?openConversationId=group')
        service.sender=Mock(return_value='simulated')
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock,patch('assistant_app.analysis.Codex') as model,patch('assistant_app.service.own_open_id',return_value='own'),patch('assistant_app.service.recent_reply_messages',return_value=messages):
            model.return_value.complete.return_value=dict(intent='approve',evidence='帮忙审核')
            clock.sleep.return_value=None
            call=ctor.return_value.__enter__.return_value.call
            call.side_effect=[snap(page)]*3+['',snap(page.replace('待审批','已通过'))]
            service.receive(msg,'corp:me','own')
            task=service.store.list()[0]
            case.start(service.config.get()['action_rules'])
            done=case.wait_for(task['id'],'sent' if clicks or '已通过' in page else 'action_replied')
            self.assertIn(expected,service.sender.call_args.args[0]['draft'])
            service.sender.assert_called_once()
            if not suffix:model.assert_not_called()
            self.assertEqual(done['snapshot']['automatic_delivery']['sender'],'peer')
            self.assertEqual(service.sender.call_args.args[0]['target'],'group')
            self.assertEqual(sum(c.args[0]=='browser_click' for c in call.call_args_list),clicks)
