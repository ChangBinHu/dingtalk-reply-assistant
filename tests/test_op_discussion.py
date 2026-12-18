import unittest
from unittest.mock import Mock, patch
from tests import test_action_rules as fixtures
from tests.test_op_approval import op, URL, ID, PAGE, snap


class Discussion(unittest.TestCase):
    def test_colloquial(self):
        model=Mock()
        for phrase in ['帮过下单子，增加操作时间','麻烦把这单批一下','帮忙放行这张工单']:
            model.complete.return_value=dict(intent='approve',evidence=phrase)
            self.assertEqual(op.request_intent(phrase+URL,{},model),'approve')
        for phrase in ['先别过下单子','如果没问题帮过下单子','帮过下单子再发布','帮过下单子吗','帮过下单子，先不要批','他说帮过下单子','帮过下单子 CM12345679']:
            model.complete.return_value=dict(intent='approve',evidence=phrase)
            self.assertNotEqual(op.request_intent(phrase+URL,{},model),'approve')

    def test_local_discussion(self):
        case=fixtures.RuleFlowTests()
        case.setUp()
        self.addCleanup(case.tearDown)
        service=case.service
        rule=fixtures.rule(op_account='test',op_group_mentions=True,op_reply=True,op_link_only=True,kind='all',target='',capability='auto',project_id='',keywords=['op.yukework.com'])
        service.config.save(dict(service.config.get(),listen_at=True,browser_pages=['*'],action_rules=[rule]))
        rules=service.config.get()['action_rules']
        service.sender=Mock()
        with patch.object(op.browser,'Session') as ctor,patch.object(op.browser,'node',return_value='node'),patch.object(op,'time',wraps=__import__('time')) as clock,patch('assistant_app.action_tasks.ActionRunner.replan',side_effect=ValueError('unexpected')):
            clock.sleep.return_value=None
            call=ctor.return_value.__enter__.return_value.call
            call.return_value=snap(PAGE)
            t=service.store.ingest(fixtures.message(text='@同事 '+URL+' 配置上线',kind='group',target='group'),inbound=dict(incoming_sender='peer',direct_mention=True,incoming_revision=op.fingerprint(rules)))
            case.start(rules)
            row=case.wait_for(t['id'],'action_blocked')
            for phrase in ['通过吧','确认没问题','直接审批']:
                self.assertTrue(op.owner_request(row,phrase))
            for phrase in ['不要审批','已通过吗','先等等','如果没问题就审批','审批并发布','他让你审批']:
                self.assertFalse(op.owner_request(row,phrase))
            self.assertFalse(op.owner_request(dict(row,source='sample'),'直接审批'))
            call.side_effect=[snap(PAGE)]*3+['',snap(PAGE.replace('待审批','已通过'))]
            service.start_action(row['id'],row['version'],'',followup='直接审批')
            done=case.wait_for(t['id'],'action_done')
            self.assertIn('已回读',done['action']['summary'])
            self.assertEqual(sum(c.args[0]=='browser_click' for c in call.call_args_list),1)
            service.sender.assert_not_called()
