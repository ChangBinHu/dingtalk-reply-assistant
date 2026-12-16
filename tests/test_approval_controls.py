import unittest
from unittest.mock import Mock,patch
from tests.test_op_approval import op,ID,PAGE,snap

CONTROL=PAGE.replace('工单编号','管控单ID').replace('上线单','容器-上线单').replace('- button "审批通过" [ref=e9]', '''- rowheader "发单人"
- cell "example"
- rowheader "创建时间"
- cell "2026-12-16 17:00"
- text: 发单审批
- text: 待审批
- cell "研发复核"
- button " 审核通过" [ref=e9] [cursor=pointer]:
  - generic [ref=e10]: 审核通过
- cell "资源审批"
- button "同意" [ref=e11]
- rowheader "变更状态"''')

@patch.object(op.time,'sleep')
class Controls(unittest.TestCase):
    def test_aliases(self,_):
        for name in ('同意','通过','确认通过','审核通过','同意审批','批准','✓ 审批通过'):
            with self.subTest(name=name):
                s=Mock()
                body=PAGE.replace('审批通过',name).replace('执行方式','发布模式').replace('手动执行','手动发布')
                s.call.side_effect=[snap(body)]*2+['',snap(body.replace('待审批','已通过'))]
                self.assertTrue(op.execute(s,ID,Mock(),'test'))
                self.assertEqual(s.call.call_args_list[2].args,('browser_click',dict(target='e9')))

    def test_review_node(self,_):
        s=Mock()
        for body in [CONTROL,CONTROL.replace('- button "','- cell "待审批"\n- button "'),
                     CONTROL.replace('- rowheader "执行方式"\n- cell "手动执行"','- generic [ref=e88]: "上线方式：手动触发"')]:
            s.call.return_value=snap(body)
            self.assertEqual(op.inspect_order(s,ID,'test')[2],'e9')

    def test_refuse(self,_):
        for body in [CONTROL.replace(' 审核通过',word) for word in
                     ('审批','通过并发布','不通过','审批通过记录','已审批通过','审批通过后上线')]+[
                CONTROL.replace('[ref=e9]','[disabled] [ref=e9]'),
                CONTROL.replace('执行方式','审批方式'),
                CONTROL.replace('执行方式','触发方式').replace('手动执行','自动'),
                CONTROL.replace('研发复核','资源审批'),
                CONTROL.replace(' 审核通过','同意').replace('- cell "资源审批"','- button "通过" [ref=e55]\n- cell "资源审批"'),
                CONTROL.replace('待审批','已审批'),
                CONTROL+'\n- rowheader "发布方式"\n- cell "自动"']:
            s=Mock()
            s.call.return_value=snap(body)
            reserve=Mock()
            with self.assertRaises(ValueError):op.execute(s,ID,reserve,'test')
            reserve.assert_not_called()
            self.assertFalse(any(c.args[0]=='browser_click' for c in s.call.call_args_list))
