import unittest
from assistant_app.rule_permissions import preview, confirm
from tests.test_action_rules import rule


def example(**changes):
    return dict(rule(description='有人请求审批服务配置',instructions='核对变更后审批通过',
                     name='配置审核',completion='回读后回复',keywords=[],project_id='',capability='auto'),**changes)


class Permissions(unittest.TestCase):
    def save(self,r,login='owner',previous=None):
        args=([r],[],previous or [])
        plan=preview(*args)
        return confirm(*args,dict(revision=plan['revision'],logins={'r':login}))[0]

    def test_modes(self):
        for mode in ('auto','answer','manual','ignore'):
            r=self.save(example(mode=mode))
            self.assertEqual(r['auto_reply'],mode in ('auto','answer'))
            self.assertEqual(bool(r.get('review_account')),mode=='auto')
            self.assertEqual(bool(r.get('review_reply')),mode in ('auto','answer'))
            self.assertNotIn('op_account',r)

    def test_order(self):
        r=self.save(example(kind='all',description='群里直接 @ 我加上线单链接即可审批',instructions='自动审批上线单'))
        self.assertTrue(r['op_reply'] and r['op_link_only'] and r['op_group_mentions'])
        self.assertNotIn('review_keys',r)

    def test_deny(self):
        for changes in [dict(instructions='只读核查，不要审批'),dict(instructions='查询审批状态'),
                        dict(description='所有问题',instructions='主动分析，必要时转人工'),
                        dict(enabled=False),dict(capability='external')]:
            r=self.save(example(**changes))
            self.assertFalse(r.get('review_account') or r.get('op_account'))

    def test_revision(self):
        r=example()
        plan=preview([r],[],[])
        with self.assertRaises(ValueError):
            confirm([dict(r,kind='all')],[],[],dict(revision=plan['revision'],logins={'r':'owner'}))
        with self.assertRaises(ValueError):self.save(r,'')

    def test_preserve_scope(self):
        old=example(review_account='owner',review_reply=True,review_keys=['Foo'])
        self.assertEqual(self.save(example(),previous=[old])['review_keys'],['Foo'])
        self.assertEqual(self.save(example(mode='answer'),previous=[old])['review_account'],'')

    def test_existing_manual_execution_order(self):
        from assistant_app.op_approval import order_grant
        old=example(kind='all',target='',description='群聊直接 @ 我并只发一个 OP 上线单详情链接即可请求审批。',
            instructions='核实单号和待审批节点，仅审批手动执行的上线单，不执行发布。')
        saved=self.save(old)
        self.assertTrue(saved.get('op_link_only'))
        other=dict(saved,id='other',op_link_only=False)
        t=dict(kind='group',source='live',target='room',profile='corp:me',snapshot=dict(direct_mention=True),
               text='@我 https://op.yukework.com/static/odin/index.html#/cm/order/detail/CM12345678')
        self.assertEqual(order_grant(t,[other,saved]),saved)
        self.assertFalse(order_grant(t,[dict(other,op_account='another'),saved]))

    def test_restricted_and_negative(self):
        r=self.save(example(description='审批服务配置 ExampleConfig'))
        self.assertEqual(r['review_keys'],['ExampleConfig'])
        for steps in ['核查审批通过情况','查询服务配置是否审批通过','禁止自动审批','预览审批通过后的结果']:
            self.assertFalse(self.save(example(instructions=steps)).get('review_account'))

    def test_targeted_order_uses_same_mode(self):
        from assistant_app.op_approval import order_workflow, PREFIX
        from assistant_app.action_rules import fingerprint
        from tests.test_action_rules import message
        import time
        saved=self.save(example(description='审批上线单',instructions='自动审批上线单并回复'))
        task=message(text='小助，审批上线单 '+PREFIX+'CM12345678',created=time.time(),version=1,
                     snapshot=dict(incoming_sender='peer',incoming_revision=fingerprint([saved])))
        cfg=dict(private_mode='all',action_rules=[saved])
        self.assertTrue(order_workflow(task,cfg)['op_reply'])
