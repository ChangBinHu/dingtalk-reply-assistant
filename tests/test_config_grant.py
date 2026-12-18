import tempfile,time,unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock,patch
from assistant_app import owner_review as review,action_rules
from assistant_app.service import Service,rule_fingerprint
from tests.test_action_rules import rule,message


class ConfigGrant(unittest.TestCase):
    key='ExampleConfig'
    rid=501
    biz=101
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Service(Path(tmp.name),sender=Mock(return_value='mock'))
        self.rule=rule(project_id='',capability='context',keywords=[],continuous=False,
                       review_keys=[self.key],review_account='owner',review_reply=True)
        self.cfg=dict(self.s.config.get(),browser_pages=[review.URL],private_mode='all',action_rules=[self.rule])
        self.s.config.get=Mock(return_value=self.cfg)
        self.s.account_cache.get=Mock(return_value=dict(user_id='me',corp_id='corp'))
        self.s.latest_unanswered=Mock(return_value=True)
        self.item=dict(id=self.rid,key=self.key,bizId=self.biz,status=1,account='owner',submitter='other',
                       canAudit=True,before=1,after=2,digest='a'*64)

    def simulate(self,results):
        t=self.s.store.ingest(message(text='小助，审批服务配置'+self.key),
            inbound=dict(incoming_sender='peer',incoming_revision=rule_fingerprint(self.cfg['action_rules'])))
        with patch.object(review,'page',return_value=nullcontext()),patch.object(review,'query',side_effect=results) as call:
            self.s.analyze_one(t,Mock())
            self.s.dispatch_auto_action()
            for _ in range(300):
                if not self.s.action_jobs:break
                time.sleep(.01)
            current=self.s.store.get(t['id'])
            self.assertNotEqual(current['status'],'action_failed',current['error'])
            self.writes=sum('submit_as' in c.kwargs for c in call.call_args_list)
            return current

    def success(self):
        return [self.item,self.item,dict(accepted=True),dict(self.item,status=2,reviewer='owner')]

    def test_submit_and_reply(self):
        t=self.simulate(self.success())
        self.assertEqual(self.writes,1)
        self.assertEqual(t['status'],'sent',t['error'])
        self.s.sender.assert_called_once()
        self.assertIn('已审核通过',t['draft'])

    def test_approve_only(self):
        self.rule['review_reply']=False
        self.simulate(self.success())
        self.assertEqual(self.writes,1)
        self.s.sender.assert_not_called()

    def test_changed(self):
        t=self.simulate([self.item,dict(self.item,digest='b'*64)])
        self.assertEqual(self.writes,0)
        self.assertIn('变化',t['reply_history'][-1]['text'])
        self.s.sender.assert_called_once()

    def test_already(self):
        t=self.simulate([dict(self.item,status=2)])
        self.assertEqual(self.writes,0)
        self.assertIn('已审核通过',t['draft'])
        self.s.sender.assert_called_once()

    def test_uncertain(self):
        t=self.simulate(self.success()[:3]+[self.item])
        self.assertEqual(self.writes,1)
        self.assertNotIn('已审核通过',t['reply_history'][-1]['text'])
        self.assertIn('未核实',t['reply_history'][-1]['text'])

    def test_invalid(self):
        action_rules.validate_rules([self.rule],[])
        for x in [dict(mode='answer'),dict(review_keys=[]),dict(review_reply='yes'),dict(review_account='',review_reply=False)]:
            with self.assertRaises(ValueError):action_rules.validate_rules([dict(self.rule,**x)],[])

    def test_wrong_key(self):
        self.rule['review_keys']=['Other']
        t=self.simulate([self.item])
        self.assertEqual(self.writes,0)
        self.assertIn('review_ticket',t['action'])
        self.s.sender.assert_not_called()

    def test_wrong_login(self):
        t=self.simulate([dict(self.item,account='other')])
        self.assertEqual(self.writes,0)
        self.assertIn('账号',t['reply_history'][-1]['text'])

    def test_stale(self):
        self.s.latest_unanswered.return_value=False
        self.simulate(self.success())
        self.assertEqual(self.writes,0)
        self.s.sender.assert_not_called()

    def test_reply_only(self):
        self.rule.update(mode='answer',review_account='')
        t=self.simulate([self.item])
        self.assertEqual(self.writes,0)
        self.assertIn('审核中',t['reply_history'][-1]['text'])

    def test_ambiguous(self):
        t=self.simulate([dict(issue='ambiguous')])
        self.assertEqual(self.writes,0)
        self.assertIn('多条',t['reply_history'][-1]['text'])

    def test_group_and_revision(self):
        self.cfg['listen_at']=True
        self.rule.update(kind='all',target='')
        t=message(kind='group',target='room',text='@本人 审批服务配置 '+self.key,
            created=time.time(),snapshot=dict(direct_mention=True,incoming_sender='peer',
            incoming_revision=rule_fingerprint(self.cfg['action_rules'])))
        self.assertEqual(review.grant(t,self.cfg),self.rule)
        t['snapshot']['direct_mention']=False
        self.assertFalse(review.grant(t,self.cfg))
        t['snapshot']['direct_mention']=True
        self.rule['review_keys']=['*']
        self.assertFalse(review.grant(t,self.cfg))
