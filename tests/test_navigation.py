import json
import subprocess
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from assistant_app import dingtalk


class NavigationTests(unittest.TestCase):
    def task(self, kind='private'):
        return dict(source='live',kind=kind,target='user-id' if kind=='private' else 'cid-group',profile='corp:user')

    def result(self, single=True, cid='cidA+/=='):
        return subprocess.CompletedProcess([],0,json.dumps({'success':True,'result':{'conversationInfo':{
            'singleChat':single,'openConversationId':cid,'title':'同事'}}}), '')

    def test_private_resolves_exact_id_with_stored_profile(self):
        with patch.object(dingtalk.subprocess,'run',return_value=self.result()) as run:
            result=dingtalk.conversation_link(self.task())
        args=run.call_args.args[0]
        self.assertIn('--open-dingtalk-id',args)
        self.assertIn('user-id',args)
        self.assertEqual(args[:3],['dws','--profile','corp:user'])
        url=urlsplit(result['url'])
        self.assertEqual((url.scheme,url.netloc,url.path),('dingtalk','dingtalkclient','/page/conversation'))
        self.assertEqual(parse_qs(url.query),{'openConversationId':['cidA+/==']})
        self.assertNotIn('send',args)

    def test_group_verifies_target_and_kind(self):
        with patch.object(dingtalk.subprocess,'run',return_value=self.result(False,'cid-group')):
            self.assertEqual(dingtalk.conversation_link(self.task('group'))['title'],'同事')
        for response in [self.result(True,'cid-group'),self.result(False,'cid-other')]:
            with patch.object(dingtalk.subprocess,'run',return_value=response),self.assertRaises(ValueError):
                dingtalk.conversation_link(self.task('group'))

    def test_sample_and_invalid_target_never_call_cli(self):
        for change in [dict(source='sample'),dict(kind='other'),dict(target='')]:
            with patch.object(dingtalk.subprocess,'run') as run,self.assertRaises(ValueError):
                dingtalk.conversation_link(dict(self.task(),**change))
            run.assert_not_called()

    def test_failures_do_not_make_up_link(self):
        for response in [subprocess.CompletedProcess([],1,'',''),subprocess.CompletedProcess([],0,'{}',''),self.result(True,'')]:
            with patch.object(dingtalk.subprocess,'run',return_value=response),self.assertRaises(ValueError):
                dingtalk.conversation_link(self.task())

    def test_legacy_default_profile_is_resolved_before_lookup(self):
        with patch.object(dingtalk,'identity',return_value={'corp_id':'corp','user_id':'user'}),patch.object(dingtalk.subprocess,'run',return_value=self.result()) as run:
            dingtalk.conversation_link(dict(self.task(),profile=''))
        self.assertEqual(run.call_args.args[0][:3],['dws','--profile','corp:user'])

    def test_cross_org_permission_error_is_actionable_without_granting_access(self):
        response = subprocess.CompletedProcess([], 1, '', json.dumps({
            'error': {'server_error_code': 'CrossOrgPermissionDenied'}}))
        with patch.object(dingtalk.subprocess, 'run', return_value=response) as run:
            with self.assertRaisesRegex(ValueError, '跨组织读取权限'):
                dingtalk.conversation_link(self.task())
        self.assertEqual(run.call_count, 1)
        self.assertNotIn('data-auth', run.call_args.args[0])
