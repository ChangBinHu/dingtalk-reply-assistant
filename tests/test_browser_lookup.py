import unittest
from assistant_app import browser_lookup as br

URL='https://admin.example.com/#/lists/orders'
OTHER='https://admin.example.com/#/lists/items'
FORM="""- textbox "业务key" [ref=e1]
- textbox "请选择" [ref=e2]: 审核中
- button "查询" [ref=e3]
- button "审核通过" [ref=e4]
- table [ref=e5]:
  - row [ref=e6]:
    - columnheader "ID"
    - columnheader "业务key"
    - columnheader "状态"
"""
ROW="""  - row [ref=e8]:
    - cell "11"
    - cell "product_8"
    - cell "审核通过"
    - button "通过" [ref=e10]
    - button "查看" [ref=e11]
"""

class Lookup(unittest.TestCase):
    def test_query(self):
        self.assertEqual(br.lookup_term('帮忙查「新品策略」'),'新品策略')
        self.assertEqual(br.lookup_term('订单号：AB-1234'),'AB-1234')
        for text in ('查看「A」和「B」','「https://x.test」','审批一下'):
            self.assertFalse(br.lookup_term(text))

    def test_cross_check(self):
        pages=iter(['- table:\n  - row:\n    - cell "2"\n    - cell "product_8"\n    - cell "新品策略"',
                    FORM,FORM,FORM+'- listitem "审核通过" [ref=e12]',FORM,
                    FORM+'- button "下一页" [ref=e7]',FORM+ROW,
                    FORM+ROW+'- dialog:\n  - text: 新品策略\n  - text: 审核时间：12:12'])
        actions=[]
        def step(url,kind,ref='',value=''):
            actions.append((url,kind,ref,value))
            return next(pages)
        result=br.lookup(URL,'新品策略',[OTHER,'https://bad.example.com/'],step,lambda _:None)
        self.assertEqual([a[2] for a in actions],['','','e1','e2','e12','e3','e7','e11'])
        self.assertEqual(actions[2][-1],'product_8')
        for word in ('新品策略','product_8','11','审核通过','12:12',OTHER):
            self.assertIn(word,result)

    def test_fail_closed(self):
        for page in [FORM+ROW+ROW, FORM+ROW.replace('查看','查看并通过'), FORM.replace('查询','确认')]:
            def step(url,kind,ref='',value=''):
                self.assertFalse(ref)
                return page
            result=br.lookup(URL,'product_8',[],step,lambda _:None)
            self.assertNotIn('查看并通过',result)
            self.assertNotIn('审核通过',result)

    def test_redirect_and_stale_controls(self):
        from unittest.mock import Mock,patch
        from assistant_app.browser_review import interact,BrowserError
        def snap(url,body):
            return '- Page URL: '+url+'\n### Snapshot\n```yaml\n'+body+'\n```'
        for change in (snap(OTHER,FORM),snap(URL,FORM.replace('业务key','密码')),snap(URL,FORM+'扫码登录')):
            session=Mock()
            session.call.side_effect=[snap(URL,''),snap(URL,FORM),change]
            with patch('assistant_app.browser_review.time.sleep'),self.assertRaises(BrowserError):
                interact(session,URL,'新品策略',[],lambda:False,lambda _:None)
            self.assertEqual([c.args[0] for c in session.call.call_args_list],
                             ['browser_tabs','browser_snapshot','browser_snapshot'])

    def test_mismatched_detail(self):
        pages=iter(['- row:\n  - cell "product_8"\n  - cell "新品策略"',
                    FORM+ROW,FORM+ROW+'- dialog:\n  - text: 新品策略旧版'])
        result=br.lookup(URL,'新品策略',[OTHER],lambda *args:next(pages),lambda _:None)
        self.assertNotIn('审核通过',result)

    def test_empty_filter_advances_to_rejected(self):
        menu=FORM+'- listitem "审核通过" [ref=e12]\n- listitem "审核驳回" [ref=e13]'
        approved=FORM.replace('审核中','审核通过')
        rejected=FORM.replace('审核中','审核驳回')
        hit=rejected+ROW.replace('审核通过','审核驳回')
        pages=iter([FORM,FORM,menu,approved,approved,menu,rejected,hit,hit+'- dialog:\n  - text: product_8'])
        result=br.lookup(URL,'product_8',[],lambda *args:next(pages),lambda _:None)
        self.assertIn('审核驳回',result)

    def test_ambiguous_filter_cannot_click_approval(self):
        menu=FORM+'- button "审核通过" [ref=e34]\n- listitem "审核通过" [ref=e35]\n- listitem "审核通过" [ref=e36]'
        pages=iter([FORM,FORM,menu])
        result=br.lookup(URL,'product_8',[],lambda *args:next(pages),lambda _:None)
        self.assertNotIn('审核通过',result)
