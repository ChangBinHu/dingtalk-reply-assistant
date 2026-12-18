import unittest
from unittest.mock import Mock, patch
from tests.test_op_approval import op, ID, URL, snap

CD='''- button "你好 test" [ref=e31]
- rowheader "管控单ID"
- cell "CM12345678"
- rowheader "工单类型"
- cell [ref=e125]:
  - text: "CD部署 (cType:"
- rowheader "发单人"
- cell "example"
- rowheader "创建时间"
- cell "2026-12-18 17:03:23"
- cell "容器CD部署"
- generic: 发单审批
- text: 发单审批
- text: 待审批
- rowheader "事件ID"
- cell "CE111"
- generic [ref=e204]: "变更内容:"
- generic [ref=e205]: "镜像上线 v1"
- cell "研发复核"
- 'cell "研发复核: test,other 展开更多审批人" [ref=e254]':
  - button "研发复核:" [ref=e265]
  - button "同意" [ref=e266] [cursor=pointer]
  - button "拒绝" [ref=e267] [cursor=pointer]
- cell "资源审批"
- cell "资源审批人"
  - button "等待审批" [ref=e278] [cursor=pointer]
- generic [ref=e288]: Tips未执行'''
DIALOG='''
- dialog "审批通过" [ref=e684]:
  - generic: 备注：
  - textbox "请输入审批通过的备注信息" [ref=e692]
  - button "取消" [ref=e695] [cursor=pointer]
  - button "确定" [ref=e696] [cursor=pointer]'''
DONE=CD[:CD.index('  - button "同意"')]+'''  - button " 审批通过" [ref=e702] [cursor=pointer]:
    - generic [ref=e704]: 审批通过
'''+CD[CD.index('- cell "资源审批"'):]


@patch.object(op.time,'sleep')
class Nodes(unittest.TestCase):
    def test_language(self,_):
        for phrase in ['再帮忙过一下','麻烦再帮我过下单子','辛苦再审批一下']:
            self.assertEqual(op.request_intent(phrase+URL,{}),'approve')
        for phrase in ['审核吧','点击同意按钮就可以了','麻烦点一下同意','直接点「同意」吧']:
            self.assertTrue(op.owner_command(phrase))
        for phrase in ['不要点同意','再等等','点同意后发布','点击同意按钮可以吗','等通知再帮忙过一下','再帮忙过一下再发布']:
            self.assertFalse(op.owner_command(phrase))
            self.assertFalse(op.semantic_phrase(phrase+URL))

    def test_dialog(self,_):
        s=Mock()
        s.call.side_effect=[snap(CD)]*2+['',snap(CD+DIALOG),'',snap(DONE)]
        reserve,check=Mock(),Mock()
        self.assertTrue(op.execute(s,ID,reserve,'test',check,owner=True))
        reserve.assert_called_once()
        self.assertEqual(check.call_count,2)
        self.assertEqual([c.args[1]['target'] for c in s.call.call_args_list if c.args[0]=='browser_click'],['e266','e696'])

    def test_readback_does_not_repeat(self,_):
        s=Mock()
        s.call.return_value=snap(DONE)
        reserve=Mock()
        with self.assertRaises(op.ApprovalStatus) as error:
            op.execute(s,ID,reserve,'test',owner=True)
        self.assertEqual(error.exception.code,'reviewed')
        reserve.assert_not_called()

    def test_delayed_modal_and_active_button(self,_):
        s=Mock()
        dialog=snap(CD.replace('[ref=e266]','[active] [ref=e266]')+DIALOG)
        s.call.side_effect=[snap(CD)]*2+['',snap(CD),dialog,'',dialog,snap(DONE)]
        outcome={}
        self.assertTrue(op.execute(s,ID,Mock(),'test',owner=True,outcome=outcome))
        self.assertEqual(outcome,dict(node='研发复核',resource_pending=True))
        self.assertEqual([c.args[1]['target'] for c in s.call.call_args_list if c.args[0]=='browser_click'],['e266','e696'])

    def test_refuse(self,_):
        for page,owner in [(CD,False),(CD.replace('等待审批','已通过'),True),(CD+'\n- text: 执行方式：自动',True),
                           (CD.replace('test,other','other'),True),(CD.replace('CD部署','未知'),True)]:
            s=Mock()
            s.call.return_value=snap(page)
            reserve=Mock()
            with self.assertRaises(ValueError):op.execute(s,ID,reserve,'test',owner=owner)
            reserve.assert_not_called()

    def test_changed_or_unsafe_dialog(self,_):
        for modal in [CD+DIALOG.replace('审批通过','审批并发布'),CD+DIALOG+DIALOG,CD+DIALOG.replace('备注：','同时执行'),
                      CD.replace('CE111','CE112')+DIALOG,CD.replace('v1','v2')+DIALOG,CD+DIALOG.replace('确定','确定并上线')]:
            s=Mock()
            s.call.side_effect=[snap(CD)]*2+['']+[snap(modal)]*5
            with self.assertRaises(ValueError):op.execute(s,ID,Mock(),'test',owner=True)
            self.assertEqual(sum(c.args[0]=='browser_click' for c in s.call.call_args_list),1)

    def test_only_review_counts(self,_):
        for page in [CD.replace('等待审批','审批通过'),CD+'\n- paragraph: 操作成功',DONE.replace('v1','v2')]:
            s=Mock()
            s.call.side_effect=[snap(CD)]*2+['']+[snap(page)]*5
            try:result=op.execute(s,ID,Mock(),'test',owner=True)
            except ValueError:continue
            self.assertFalse(result)
