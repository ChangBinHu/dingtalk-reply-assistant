import unittest
from unittest.mock import patch
from assistant_app.config import validate_config
from assistant_app.browser_review import target, extract, review, BrowserError

URL='https://admin.example.com/config/#/list'
PAGE='### Page\n- Page URL: '+URL+'\n### Snapshot\n```yaml\n- main: ConfigA 状态 待审核\n```'

class BrowserTests(unittest.TestCase):
    def test_exact_page_only(self):
        self.assertEqual(validate_config({})['browser_pages'],[])
        for url in ['http://example.org/', 'https://localhost/', 'https://admin.example.com/?token=a',URL+'?k=1','https://u:p@admin.example.com/', 'https://*.example.com/', 'https://127.0.0.1/','https://admin.example.com/../x']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_config({'browser_pages':[url]})
        cfg=validate_config({'browser_pages':[URL]})
        self.assertEqual(target('查看 '+URL+' 页面',cfg['browser_pages']),URL)
        self.assertIsNone(target('查看 '+URL+'2', [URL]))
        self.assertIsNone(target('查看 '+URL+'?a=b', [URL]))
        self.assertIsNone(target('查看 '+URL, []))
        self.assertIsNone(target(URL+' https://b.example.org/', [URL,'https://b.example.org/']))

    def test_mismatched_login_or_sensitive(self):
        self.assertIn('ConfigA',extract(PAGE,URL))
        for response in [PAGE.replace(URL,URL+'/other'),PAGE.replace('ConfigA','password=abc'),PAGE.replace('ConfigA','请扫码登录'),PAGE.replace(URL,'https://sso.example.org/'), '']:
            with self.assertRaises(BrowserError):extract(response,URL)

    def test_fixed_tools(self):
        with patch('assistant_app.browser_review.status',return_value={'installed':True}),patch('assistant_app.browser_review.Session') as client, patch('assistant_app.browser_review.time.sleep'):
            call=client.return_value.__enter__.return_value.call
            call.side_effect=[PAGE,PAGE]
            self.assertIn('ConfigA',review(URL,lambda:False))
            self.assertEqual([c.args for c in call.call_args_list],[('browser_tabs',{'action':'new','url':URL}),('browser_snapshot',{})])

    def test_automatic_read_and_failure_are_grounded(self):
        from assistant_app.action_tasks import ActionRunner
        class Fake:
            def complete(self,prompt,schema):
                self.prompt=prompt
                return dict(blocked=False,summary='核查完毕',findings='页面状态',uncertainties=[],
                            evidence=[],edits=[],suggested_checks=[],reply='查询结果')
        model=Fake()
        runner=ActionRunner(model)
        runner.browser_pages=[URL]
        task=dict(text='查看 '+URL,analysis={'action_plan':dict(execution_mode='auto',goal='查看',workflow=dict(capability='context'))},snapshot={})
        with patch('assistant_app.browser_review.review',return_value='ConfigA') as read:
            result=runner.run(task,None)
            self.assertIn('ConfigA',model.prompt)
            self.assertIn('Playwright MCP browser_snapshot',model.prompt)
            self.assertIn('observed_at',model.prompt)
            self.assertTrue(result['tool_calls'][0]['success'])
            self.assertEqual(result['reply'],'查询结果')
            task['text']='查看未授权页面'
            task['analysis']['action_plan']['goal']=URL
            runner.run(task,None)
            self.assertEqual(read.call_count,1)
            task['text']=URL
            task['analysis']['action_plan'].update(execution_mode='manual',goal='再检查一次')
            task['discussion']=[dict(role='user',text='为什么不能截图')]
            runner.run(task,None)
            self.assertEqual(read.call_count,2)
            task['analysis']['action_plan']['goal']='检查 https://other.example.com/'
            runner.run(task,None)
            self.assertEqual(read.call_count,2)
        task['analysis']['action_plan'].update(execution_mode='auto',goal='查看')
        task.pop('discussion')
        task['text']=URL
        with patch('assistant_app.browser_review.review',side_effect=BrowserError('请重新登录')):
            result=runner.run(task,None)
            self.assertTrue(result['blocked'])
            self.assertEqual(result['reply'],'')
            self.assertIn('重新登录',result['findings'])

    def test_any_site(self):
        validate_config({'browser_pages':['*']})
        self.assertEqual(target(URL,['*']),URL)
        self.assertEqual(target('https://pms.example.com/view?id=1',['*']),'https://pms.example.com/view?id=1')
        self.assertEqual(target('http://admin.example.org',['*']),'http://admin.example.org/')
        for text in ['https://u:p@admin.example.com/',URL+'?token=secret',URL+'?%74oken=abc','http://127.0.0.1/','file:///etc/',URL+' https://other.org/']:
            self.assertIsNone(target(text,['*']))

    def test_network_scope_is_independent_of_sop_lookup_pages(self):
        with patch('assistant_app.browser_review.status',return_value={'installed':True}),patch('assistant_app.browser_review.Session') as client,patch('assistant_app.browser_review.interact',return_value='ok'),patch('assistant_app.browser_review.time.sleep'):
            client.return_value.__enter__.return_value.call.return_value=PAGE
            for scope in ([],[URL],['*']):
                for term in ('','ConfigA'):
                    review(URL,browser_pages=scope,term=term,pages=[URL])
                    args=client.call_args.args[0]
                    if scope==['*']:
                        self.assertNotIn('--allowed-origins',args)
                    else:
                        self.assertEqual(args[args.index('--allowed-origins')+1],'https://admin.example.com')

    def test_wildcard_still_rejects_top_level_redirect(self):
        with patch('assistant_app.browser_review.status',return_value={'installed':True}),patch('assistant_app.browser_review.Session') as client:
            client.return_value.__enter__.return_value.call.return_value=PAGE.replace(URL,'https://other.example.com/')
            with self.assertRaises(BrowserError):review(URL,browser_pages=['*'])
