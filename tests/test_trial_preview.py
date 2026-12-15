import unittest
from unittest.mock import patch
from tests import test_action_rules as rules
from tests.test_op_approval import op,URL,snap,PAGE

class Preview(unittest.TestCase):
    def setUp(self):
        self.case=rules.RuleFlowTests()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.service=self.case.service
        self.service.config.save(dict(self.service.config.get(),private_mode='all',browser_pages=['*']))

    @patch.object(op.browser,'node',return_value='node')
    @patch.object(op.browser,'Session')
    @patch.object(op,'process')
    def test_read_only(self,process,session,node):
        call=session.return_value.__enter__.return_value.call
        self.case.start([rules.rule(op_account='test',op_all_private=True,op_reply=True,target='',capability='auto',project_id='',keywords=['审批'],instructions='审批上线单')])
        with patch.object(op,'time') as clock,patch.object(self.service,'approval_reply') as send:
            for status,expected in [('待审批','模拟'),('已通过','不重复')]:
                call.return_value=snap(PAGE.replace('待审批',status))
                task=self.service.sample('小助, 审批上线单 '+URL)
                done=self.case.wait_for(task['id'],'action_done')
                self.assertIn(expected,done['action']['summary'])
                self.assertTrue(done['draft'])
                self.assertTrue(done['snapshot']['rule_preview']['reply'])
                self.assertFalse(done['snapshot']['rule_decision'].get('op_approval'))
            self.assertEqual({c.args[0] for c in call.call_args_list},{'browser_tabs','browser_snapshot'})
            process.assert_not_called()
            send.assert_not_called()

    def test_ignore_only_in_unscoped_private_preview(self):
        self.case.start([rules.rule(mode='ignore',target='')])
        task=self.service.sample('帮忙检查退款金额')
        done=self.case.wait_for(task['id'],'resolved')
        self.assertFalse(done['snapshot']['rule_preview']['reply'])
        self.assertFalse(self.case.analysis_calls)

    def test_no_real_recipient(self):
        self.case.start([rules.rule(mode='ignore',target='peer')])
        task=self.service.sample('帮忙检查退款金额')
        done=self.case.wait_for(task['id'],'action_ready')
        self.assertNotEqual(done['snapshot']['rule_preview']['name'],'检查退款')
