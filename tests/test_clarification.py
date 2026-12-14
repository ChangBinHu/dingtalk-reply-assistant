import unittest
from unittest.mock import patch
from assistant_app import auto_reply
from assistant_app.action_rules import semantic_decide
from assistant_app.browser_review import historical_page
from tests.test_auto_reply import opt
from tests.test_action_rules import message
from tests.test_semantic_rules import Model,row

class Clarification(unittest.TestCase):
    def test_independent_permission(self):
        t=message()
        for mode in ['auto','manual','ignore']:
            d=semantic_decide(t,[opt(id='b',mode=mode,auto_reply=False,continuous=False),opt()],[],
                              model=Model([row('b','uncertain'),dict(row(),question_match=True)]))
            self.assertTrue(d['prepare_required'])
            self.assertEqual(d.get('question_rule'), 'r' if mode=='auto' else None)
        for match in ['uncertain','no']:
            d=semantic_decide(t,[opt()],[],model=Model([row(match=match)]))
            self.assertFalse(d.get('question_rule'))

    def test_page(self):
        url='https://example.org/#/changes'
        args=('请处理发布申请', ['发布申请 '+url])
        self.assertEqual(historical_page(*args,['*'],{url}),url)
        self.assertIsNone(historical_page(*args,['*'],set()))
        self.assertIsNone(historical_page(*args,[],{url}))
        self.assertIsNone(historical_page('请处理发布申请',[args[1][0],'发布申请 '+url+'2'],['*'],{url,url+'2'}))
        self.assertIsNone(historical_page('请处理发布申请',['其他业务 '+url],['*'],{url}))

    def test_question_is_fixed_and_verified(self):
        task=message(snapshot={},action=dict(findings='缺少申请编号',uncertainties=['缺编号']))
        with patch('assistant_app.auto_reply.Codex.complete',return_value={'need':'record'}):
            self.assertEqual(auto_reply.business_question(task,''),'方便发一下申请链接或编号吗？')
        with patch('assistant_app.auto_reply.Codex.complete',return_value={'need':'审批通过'}):
            self.assertFalse(auto_reply.business_question(task,''))
