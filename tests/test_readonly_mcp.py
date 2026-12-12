import unittest
from unittest.mock import patch
from assistant_app import readonly_mcp as mcp
from assistant_app.local_codex import restrict_queries


class ReadonlyTests(unittest.TestCase):
    def test_identity_and_restrictions(self):
        original=dict(url=mcp.SHIP,disabled_tools=['ship_env_list'],enabled_tools=['ship_env_list','ship_env_get_configmap','ship_env_set_configmap'])
        for url in [mcp.SHIP+'.invalid',mcp.SHIP+'?override=1','http://ship.yukework.com/ship-mcp/mcp']:
            server=dict(tools={},default_tools_approval_mode='writes')
            restrict_queries('ship-mcp',server,dict(original,url=url))
            self.assertEqual(server['tools'],{})
        server=dict(tools={},default_tools_approval_mode='writes')
        restrict_queries('renamed',server,original)
        self.assertEqual(server['enabled_tools'],['ship_env_get_configmap'])
        self.assertNotIn('url',server)
        self.assertNotIn('http_headers',server)
        for opt in [dict(default_tools_approval_mode='prompt'),dict(tools={'ship_env_get_configmap':dict(approval_mode='prompt')}),dict(enabled=False)]:
            self.assertEqual(mcp.allowed(dict(original,**opt)),[])

    def test_deny_unverified_call(self):
        with patch.object(mcp,'rpc') as rpc:
            for name in ['ship_env_set_configmap','get_and_delete','ship_env_deploy_image']:
                with self.assertRaises(ValueError):
                    mcp.query(dict(url=mcp.SHIP),name,{})
            rpc.assert_not_called()

    def test_masks_values_and_reports_empty_keys(self):
        files=[dict(name='a.yaml',contents='tas:\n  token: some-secret\n'),dict(name='b.yaml',contents='other: value')]
        result=mcp.config_keys(dict(config_maps=[dict(name='test',files=files)]))
        self.assertIn('tas',str(result))
        for value in ('some-secret','value','token'):self.assertNotIn(value,str(result))
        with self.assertRaises(ValueError):mcp.config_keys(dict(config_maps=[]))

    def test_only_requested_section_and_no_values(self):
        data=dict(config_maps=[dict(name='conf',files=[dict(name='a.yaml',contents=
            'other:\n  unrelated: true\nfeature:\n  url: private-url\n  params:\n    timeout: 1\nend: x')])])
        with patch.object(mcp,'rpc',return_value=data) as rpc:
            result=mcp.query(dict(url=mcp.SHIP),'ship_env_get_configmap',
                             dict(ns='n',app='a',env_domain='base',section='feature'))
            self.assertEqual(result[0]['section_keys'],['url','params','params.timeout'])
            self.assertNotIn('section',rpc.call_args.args[2])
            self.assertNotIn('private-url',str(result))
            self.assertNotIn('unrelated',str(result))

    def test_second_http_profile_uses_same_checks(self):
        other='https://example.invalid/mcp'
        with patch.dict(mcp.PROFILES,{other:{'read_record':(('id',),('id',),lambda data,args:data['status'],'lookup')}}):
            with patch.object(mcp,'rpc',return_value={'status':'ok'}) as rpc:
                self.assertEqual(mcp.query(dict(url=other),'read_record',dict(id='example')),'ok')
                with self.assertRaises(ValueError):mcp.query(dict(url=other),'read_record',dict(id='example',write='true'))
                self.assertEqual(rpc.call_count,1)
