import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from assistant_app.server import make_server
from assistant_app.service import Service


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.sent = []
        self.service = Service(Path(self.temp.name), sender=lambda task: self.sent.append(task) or 'ok')
        self.http = make_server(self.service, 0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.http.server_port

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port)
        conn.request(method, path, json.dumps(body) if body is not None else None, headers or {})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, json.loads(data) if data else None

    def headers(self):
        return {'Content-Type': 'application/json', 'X-Assistant-Token': self.service.token,
                'Origin': f'http://127.0.0.1:{self.port}'}

    def test_capabilities_are_read_only_native_overview(self):
        from unittest.mock import patch
        with patch('assistant_app.local_codex.overview',return_value={'source':'local_codex','servers':[],'skills':[]}) as read:
            code,data=self.request('GET','/api/capabilities')
            self.assertEqual(code,200);self.assertEqual(data['source'],'local_codex');read.assert_called_once()
            self.assertIn('version',data['inference'])
            self.assertIn('tier',data['inference'])
        self.assertEqual(self.request('POST','/api/capabilities',{'action':'save'},self.headers())[0],404)

    def test_task_list_keeps_only_image_matching_context(self):
        from unittest.mock import patch
        row={'id':'image','text':'[图片消息](mediaId=x)','draft':'reply','analysis':{},'receipt':'',
             'snapshot':{'images':{'count':1},'conversation_context':{'current':{'message_id':'m'},
                 'nearby':[{'text':'old'},{'text':'visible anchor'}],'quotes':[{'text':'private quote'}]},'code':'private code'}}
        with patch.object(self.service.store,'list',return_value=[row]):
            code,rows=self.request('GET','/api/tasks')
        self.assertEqual(code,200)
        snapshot=rows[0]['snapshot']
        self.assertEqual(snapshot['conversation_context']['nearby'],[{'text':'visible anchor'}])
        self.assertNotIn('quotes',snapshot['conversation_context'])
        self.assertNotIn('code',snapshot)
        self.assertNotIn('draft',rows[0])

    def test_login_requires_local_token_and_origin(self):
        from unittest.mock import patch
        with patch.object(self.service.auth, 'start', return_value={'status':'pending'}) as start:
            self.assertEqual(self.request('POST','/api/auth',{'action':'login'},{'Content-Type':'application/json'})[0],403)
            headers=self.headers();headers['Origin']='https://example.com'
            self.assertEqual(self.request('POST','/api/auth',{'action':'login'},headers)[0],403)
            start.assert_not_called()
            self.assertEqual(self.request('POST','/api/auth',{'action':'login'},self.headers())[0],200)
            start.assert_called_once_with('login',self.service.config.get()['profile'])

    def test_health_identifies_compatible_backend_without_private_state(self):
        code, data = self.request('GET', '/api/health')
        self.assertEqual(code, 200)
        self.assertEqual(data, {'product': 'DingCodeAssistant', 'protocol': 1})

    def test_setup_is_available_before_account_login(self):
        code, data = self.request('GET', '/api/setup')
        self.assertEqual(code, 200)
        self.assertIn('dependencies', data)
        self.assertNotIn('token', data)

    def test_cross_origin_and_missing_token_cannot_mutate(self):
        code, _ = self.request('POST', '/api/sample', {'text': '测试'})
        self.assertEqual(code, 403)
        headers = self.headers()
        headers['Origin'] = 'https://evil.example'
        code, _ = self.request('POST', '/api/sample', {'text': '测试'}, headers)
        self.assertEqual(code, 403)

    def test_memory_management_requires_token_and_never_sends(self):
        self.service.knowledge_profile=lambda: 'corp:user'
        task=self.service.store.ingest(dict(key='question',kind='private',target='user',sender='同事',text='问题',source='live',profile='corp:user'))
        self.service.memory.add(task,dict(messageId='reply',conversationId='cid',text='我看下'),'learned')
        code,data=self.request('GET','/api/memory')
        self.assertEqual(code,200)
        sample=data['samples'][0]
        code,_=self.request('POST','/api/memory',dict(action='confirm',id=sample['id']))
        self.assertEqual(code,403)
        code,data=self.request('POST','/api/memory',dict(action='confirm',id=sample['id']),self.headers())
        self.assertEqual(code,400)
        code,data=self.request('GET','/api/memory')
        self.assertEqual(data['samples'][0]['status'],'learned')
        code,data=self.request('POST','/api/memory',dict(action='remove',id=sample['id']),self.headers())
        self.assertEqual(code,200)
        self.assertEqual(data['samples'],[])
        self.assertEqual(self.sent,[])

    def test_directory_picker_requires_authenticated_request(self):
        from unittest.mock import patch
        with patch('assistant_app.server.choose_directory', return_value={'path':None}) as choose:
            code,_=self.request('POST','/api/directories/select',{'initial':''})
            self.assertEqual(code,403)
            choose.assert_not_called()
            code,data=self.request('POST','/api/directories/select',{'initial':''},self.headers())
            self.assertEqual(code,200)
            self.assertIsNone(data['path'])
            choose.assert_called_once_with('')

    def test_reply_reconciliation_requires_token_and_version(self):
        from unittest.mock import patch
        task=self.service.store.ingest(dict(key='peer:original',kind='private',target='peer',sender='同事',text='问题',source='live'))
        path='/api/tasks/'+task['id']+'/reconcile'
        with patch.object(self.service,'reconcile_reply',return_value={'verified':True,'task':task}) as check:
            self.assertEqual(self.request('POST',path,{'version':task['version']})[0],403)
            check.assert_not_called()
            self.assertEqual(self.request('POST',path,{},self.headers())[0],400)
            check.assert_not_called()
            self.assertEqual(self.request('POST',path,{'version':task['version']},self.headers())[0],200)
            check.assert_called_once_with(task['id'],task['version'],display=False)
            check.reset_mock()
            self.assertEqual(self.request('POST',path,{'version':task['version'],'purpose':'display'},self.headers())[0],200)
            check.assert_called_once_with(task['id'],task['version'],display=True)
            check.reset_mock()
            self.assertEqual(self.request('POST',path,{'version':task['version'],'purpose':'unknown'},self.headers())[0],400)
            check.assert_not_called()

    def test_dns_rebinding_host_is_rejected(self):
        code, _ = self.request('GET', '/api/state', headers={'Host': 'evil.example'})
        self.assertEqual(code, 403)

    def test_approval_sends_only_stored_target_and_exact_draft(self):
        task = self.service.store.ingest(dict(key='real', kind='group', target='original-group',
                                             sender='同事', text='问题', source='live', profile='test-corp'))
        self.service.store.start_analysis(task['id'], 'crushie')
        task = self.service.store.finish_analysis(task['id'], {'reply': '已审核文字'}, {})
        path = '/api/tasks/'+task['id']+'/send'
        code, _ = self.request('POST', path, {'version': task['version'], 'confirmed': False}, self.headers())
        self.assertEqual(code, 409)
        self.assertFalse(self.sent)
        code, _ = self.request('POST', path, {'version': task['version'], 'confirmed': True, 'target': 'attacker'}, self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(self.sent[0]['target'], 'original-group')
        self.assertEqual(self.sent[0]['draft'], '已审核文字')
        code, _ = self.request('POST', path, {'version': task['version'], 'confirmed': True}, self.headers())
        self.assertEqual(code, 409)
        self.assertEqual(len(self.sent), 1)

    def test_sample_is_created_but_never_sendable(self):
        code, data = self.request('POST', '/api/sample', {'text': 'Crushie 故事聊天列表'}, self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(data['source'], 'sample')
        self.assertFalse(self.sent)

    def test_unified_permission_preview_and_save(self):
        from tests.test_rule_permissions import example
        from unittest.mock import patch
        cfg=dict(self.service.config.get(),action_rules=[example()])
        code,plan=self.request('POST','/api/rules/preview',cfg,self.headers())
        self.assertEqual(code,200)
        self.assertEqual(plan['rows'][0]['write'],'config')
        self.assertFalse(self.service.config.get()['action_rules'])
        self.assertEqual(self.request('POST','/api/config',cfg,self.headers())[0],400)
        cfg['rule_confirmation']=dict(revision=plan['revision'],logins={'r':'owner'})
        with patch.object(self.service,'knowledge_profile',return_value='corp:me'):
            code,data=self.request('POST','/api/config',cfg,self.headers())
        self.assertEqual(code,200,data)
        self.assertTrue(data['action_rules'][0]['review_reply'])
        self.assertFalse(self.sent)

    def test_notification_settings_apply_without_restarting_message_listeners(self):
        from unittest.mock import patch
        cfg=self.service.config.get()
        cfg.update(notifications=False,assistant_avatar=False)
        with patch.object(self.service,'restart_listeners') as restart:
            code,_=self.request('POST','/api/config',cfg,self.headers())
            self.assertEqual(code,200)
            restart.assert_not_called()
        code,feed=self.request('GET','/api/activity')
        self.assertEqual(code,200)
        self.assertFalse(feed['enabled'])
        self.assertFalse(feed['show_avatar'])
        self.assertEqual(feed['items'],[])
        self.assertFalse(self.sent)

    def test_conversation_endpoint_resolves_stored_task_without_sending(self):
        from unittest.mock import patch
        task=self.service.store.ingest(dict(key='nav',kind='private',target='real-user',
                                           sender='同事',text='问题',source='live',profile='stored-corp'))
        path='/api/tasks/'+task['id']+'/conversation'
        with patch('assistant_app.service.conversation_link',return_value={'url':'dingtalk://test','title':'同事'}) as resolve:
            code,_=self.request('GET',path)
            self.assertEqual(code,200)
            self.assertEqual(resolve.call_args.args[0]['target'],'real-user')
            self.assertEqual(resolve.call_args.args[0]['profile'],'stored-corp')
            self.assertEqual(self.request('GET',path)[0],200)
            self.assertEqual(resolve.call_count,1)
        self.assertEqual(self.service.store.get(task['id']),task)
        self.assertFalse(self.sent)
        self.service.conversation_cache.clear()
        with patch('assistant_app.service.conversation_link',side_effect=ValueError('解析失败')):
            code,data=self.request('GET',path)
            self.assertEqual((code,data['error']),(400,'解析失败'))
        code,_=self.request('GET','/api/tasks/missing/conversation')
        self.assertEqual(code,404)

    def test_send_timeout_stays_uncertain(self):
        def fail(_):
            raise TimeoutError('no reply')
        self.service.sender = fail
        task = self.service.store.ingest(dict(key='real', kind='private', target='user1', sender='同事', text='问题', source='live'))
        self.service.store.start_analysis(task['id'], 'crushie')
        task = self.service.store.finish_analysis(task['id'], {'reply': '你好'}, {})
        code, result = self.request('POST', '/api/tasks/'+task['id']+'/send',
                                   {'version': task['version'], 'confirmed': True}, self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(result['status'], 'send_unknown')

    def test_chat_knowledge_scoping_delete_and_token(self):
        from unittest.mock import patch
        with patch.object(self.service.account_cache,'get',return_value=dict(corp_id='corp',user_id='me')):
            for p in ['corp:me','other:me']:
                self.service.chat_knowledge.ingest(dict(profile=p,key='m',target='c',kind='group',sender='同事',text='退款规则：支付后七天内申请，需要订单号。'))
            code,data=self.request('GET','/api/chat-knowledge')
            self.assertEqual(code,200)
            self.assertEqual(len(data['entries']),1)
            ident=data['entries'][0]['id']
            self.assertEqual(self.request('POST','/api/chat-knowledge',dict(action='remove',id=ident))[0],403)
            code,data=self.request('POST','/api/chat-knowledge',dict(action='remove',id=ident),self.headers())
            self.assertEqual(code,200)
            self.assertEqual(data['stats']['count'],0)
            self.assertEqual(self.service.chat_knowledge.stats('other:me')['count'],1)
            self.assertEqual(self.sent,[])

    def test_chat_knowledge_identity_failure_is_actionable(self):
        from unittest.mock import patch
        with patch.object(self.service.account_cache,'get',side_effect=RuntimeError('private output')):
            code,data=self.request('GET','/api/chat-knowledge')
            self.assertEqual(code,400)
            self.assertNotIn('private output',data['error'])

    def test_style_update_requires_token_and_never_sends(self):
        from unittest.mock import patch
        self.service.knowledge_profile=lambda:'corp:user'
        with patch.object(self.service,'update_style') as update:
            code,_=self.request('POST','/api/memory',{'action':'summarize'})
            self.assertEqual(code,403)
            update.assert_not_called()
            code,data=self.request('POST','/api/memory',{'action':'summarize'},self.headers())
            self.assertEqual(code,200)
            update.assert_called_once_with(force=True)
            self.assertIn('style',data)
            self.assertEqual(self.sent,[])

    def test_edit_style_checks_account_length_and_version(self):
        self.service.knowledge_profile=lambda **kwargs:'corp:user'
        body=dict(action='save_style',profile='corp:user',updated=0,text='先说结论。')
        self.assertEqual(self.request('POST','/api/memory',body)[0],403)
        self.assertEqual(self.request('POST','/api/memory',dict(body,profile='other'),self.headers())[0],400)
        code,data=self.request('POST','/api/memory',body,self.headers())
        self.assertEqual(code,200)
        self.assertEqual(data['style']['summary'],'先说结论。')
        self.assertEqual(self.request('POST','/api/memory',body,self.headers())[0],400)
        self.assertEqual(self.sent,[])


if __name__ == '__main__':
    unittest.main()

    def test_action_start_requires_token_version_and_explicit_click(self):
        from unittest.mock import patch
        task=self.service.store.ingest(dict(key='todo',kind='private',target='x',sender='同事',text='检查退款',source='sample',profile=''))
        self.service.store.start_analysis(task['id'],'')
        task=self.service.store.finish_analysis(task['id'],dict(needs_reply=False,action_plan=dict(title='检查',goal='检查退款',missing=[],keywords=['refund'])),{})
        path='/api/tasks/'+task['id']+'/start-action'
        with patch.object(self.service,'start_action',return_value=dict(status='action_running')) as start:
            self.assertEqual(self.request('POST',path,dict(version=task['version']))[0],403)
            self.assertEqual(self.request('POST',path,{},self.headers())[0],400)
            start.assert_not_called()
            self.assertEqual(self.request('POST',path,dict(version=task['version'],project_id='p',goal='检查退款'),self.headers())[0],200)
            start.assert_called_once_with(task['id'],task['version'],'p','检查退款')
        self.assertEqual(self.sent,[])
