import json,os,tempfile,tomllib,unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.local_codex import overview,prepare,toml

class LocalCodexTests(unittest.TestCase):
 def test_live_config_snapshot_masks_secrets_and_overrides_unsafe_permissions(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CODEX_HOME':d}):
   root=Path(d);config=root/'config.toml'
   cfg=dict(model='test',notify=['unsafe-command'],approval_policy='never',sandbox_mode='danger-full-access',mcp_servers={'server':dict(command='/test/mcp',env={'TOKEN':'secretvalue'},enabled_tools=['read','write'],default_tools_approval_mode='approve',tools={'write':dict(approval_mode='approve'),'strict':dict(approval_mode='prompt')})})
   config.write_text(toml('mcp_servers')+' = '+toml(cfg['mcp_servers'])+'\n'+ '\n'.join(toml(k)+' = '+toml(v) for k,v in cfg.items() if k!='mcp_servers'))
   (root/'auth.json').write_text('local-secret');(root/'skills/demo').mkdir(parents=True);(root/'skills/demo/SKILL.md').write_text('test')
   before=config.read_bytes();view=overview();self.assertNotIn('secretvalue',json.dumps(view));self.assertEqual(view['servers'][0]['name'],'server')
   with tempfile.TemporaryDirectory() as t:
    env=prepare(t);snap=tomllib.loads((Path(env['CODEX_HOME'])/'config.toml').read_text());server=snap['mcp_servers']['server']
    self.assertIn('/usr/local/bin',env['PATH'].split(os.pathsep));self.assertEqual(server['env']['TOKEN'],'secretvalue');self.assertEqual(server['enabled_tools'],['read','write'])
    self.assertEqual(server['default_tools_approval_mode'],'writes');self.assertEqual(server['tools']['write']['approval_mode'],'writes');self.assertEqual(server['tools']['strict']['approval_mode'],'prompt')
    self.assertEqual(snap['sandbox_mode'],'read-only');self.assertEqual(snap['notify'],[])
    self.assertTrue((Path(env['CODEX_HOME'])/'auth.json').is_symlink());self.assertTrue((Path(env['CODEX_HOME'])/'skills').is_symlink())
   self.assertEqual(config.read_bytes(),before)
   config.write_text('[mcp_servers.new]\ncommand="/new"\n')
   self.assertEqual(overview()['servers'][0]['name'],'new')
 def test_missing_and_invalid_config(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CODEX_HOME':d}):
   self.assertFalse(overview()['config_exists'])
   (Path(d)/'config.toml').write_text('secret = [broken')
   with self.assertRaisesRegex(ValueError,'无法读取'):overview()
 def test_codex_keeps_ordinary_analysis_isolated_and_actions_use_native(self):
  from assistant_app.analysis import Codex
  commands=[]
  class FakeProcess:
   returncode=0
   def __init__(self,args,**kw):
    commands.append((args,kw['env']));self.output=Path(args[args.index('--output-last-message')+1])
   def communicate(self,*a,**kw):self.output.write_text('{"ok":true}');return None,''
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CODEX_HOME':d}),patch('assistant_app.analysis.subprocess.Popen',FakeProcess),patch('assistant_app.local_codex.command',return_value='/test/codex'):
   Codex().complete('test',{});Codex('explicit-model',local_capabilities=True).complete('test',{})
  self.assertIn('--ignore-user-config',commands[0][0]);self.assertNotIn('--ignore-user-config',commands[1][0])
  self.assertNotEqual(commands[1][1]['CODEX_HOME'],d)
  args=commands[1][0];self.assertEqual(args[args.index('--sandbox')+1],'read-only');self.assertIn('approval_policy="never"',args)
  self.assertEqual(args[args.index('--model')+1],'explicit-model')
  for feature in ('shell_tool','apps','plugins','hooks'):
   index=args.index(feature);self.assertEqual(args[index-1],'--disable')

 def test_default_model_does_not_inherit_desktop_selection(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'CODEX_HOME':d}):
   cfg=Path(d)/'config.toml'
   for provider in ('','openai','custom'):
    original='model="desktop-only"\n'+(f'model_provider="{provider}"\n' if provider else '')
    cfg.write_text(original)
    with tempfile.TemporaryDirectory() as temp:
     snapshot=tomllib.loads((Path(prepare(temp)['CODEX_HOME'])/'config.toml').read_text())
     self.assertEqual(snapshot.get('model'),'desktop-only' if provider=='custom' else None)
    self.assertEqual(cfg.read_text(),original)

 def test_skill_reader_rejects_non_catalog_paths_disabled_and_sensitive_content(self):
  from assistant_app.readonly_mcp import skill_files,skill_text
  from assistant_app.auto_reply import successful_queries
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)
   for name,body in [('demo','示例步骤'),('bad','password=hidden'),('off','disabled')]:
    path=root/'skills'/name/'SKILL.md'
    path.parent.mkdir(parents=True)
    path.write_text(body)
   files=skill_files(root,dict(skills=dict(config=[dict(path=str(path),enabled=False)])))
   self.assertEqual(skill_text(files,'read_user_skill',dict(skill='demo'))['instructions'],'示例步骤')
   for key in ['bad','off','../demo',str(path)]:
    with self.assertRaises(ValueError):skill_text(files,'read_user_skill',dict(skill=key))
   self.assertFalse(successful_queries(dict(tool_calls=[dict(server='ding_user_skills',tool='read_user_skill',success=True)])))
