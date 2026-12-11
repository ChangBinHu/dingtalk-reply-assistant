"""Read native Codex configuration afresh; no second maintained tool configuration."""
import json
import os
import shutil
from pathlib import Path
import tomllib

MODEL_KEYS=('model','model_provider','model_providers','model_reasoning_effort','model_reasoning_summary','model_verbosity','service_tier','cli_auth_credentials_store','mcp_oauth_credentials_store')
MCP_KEYS=('command','args','cwd','env','env_vars','url','bearer_token_env_var','http_headers','env_http_headers','enabled','startup_timeout_sec','tool_timeout_sec','required','enabled_tools','disabled_tools','oauth','omit_tools_from')

def home():return Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').expanduser().resolve()

def command():
    candidates=[shutil.which('codex'),'/opt/homebrew/bin/codex','/usr/local/bin/codex',str(Path.home()/'.local/bin/codex')]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate,os.X_OK):return str(candidate)
    raise ValueError('复用本机能力需要完整 Codex CLI；请先安装并登录，精简内置 CLI 不提供全部工具运行依赖')


def read():
    root=home();path=root/'config.toml'
    if not path.exists():return root,{}
    try:
        if path.stat().st_size>2*1024*1024:raise ValueError('Codex 配置文件过大')
        return root,tomllib.loads(path.read_text())
    except (OSError,tomllib.TOMLDecodeError):raise ValueError('无法读取本机 Codex 配置，请在 Codex 中修正后刷新') from None

def overview():
    root,cfg=read();servers=[]
    for name,entry in cfg.get('mcp_servers',{}).items():
        if isinstance(entry,dict):servers.append(dict(name=name,enabled=entry.get('enabled',True),transport='http' if entry.get('url') else 'stdio'))
    roots=[root/'skills',Path.home()/'.agents/skills']
    skills=[];seen=set()
    for directory in roots:
        if not directory.is_dir():continue
        for path in directory.glob('*/SKILL.md'):
            if path.resolve() in seen:continue
            seen.add(path.resolve());skills.append(dict(name=path.parent.name,path=str(path)))
            if len(skills)>=500:break
    try:binary=command()
    except ValueError:binary=''
    return dict(cli_path=binary,cli_available=bool(binary),source='local_codex',home=str(root),config_path=str(root/'config.toml'),config_exists=(root/'config.toml').is_file(),servers=servers,skills=skills,
                message='配置由本机 Codex 维护；每次待办重新读取。自动核查仅开放被服务标记为只读的 MCP 工具，写操作和未标注工具不自动执行。',
                limitations=['不继承 shell、通知钩子、插件执行权限和免确认写权限。','桌面专属浏览器工具不会自动变成 CLI 能力。','Skills 可发现；依赖被禁用工具的步骤无法执行。'])

def toml(value):
    if isinstance(value,str):return json.dumps(value,ensure_ascii=False)
    if isinstance(value,bool):return 'true' if value else 'false'
    if isinstance(value,(int,float)):return str(value)
    if isinstance(value,list):return '['+', '.join(toml(x) for x in value)+']'
    if isinstance(value,dict):return '{ '+', '.join(toml(k)+' = '+toml(v) for k,v in value.items())+' }'
    raise ValueError('不支持的 Codex 配置类型')

def prepare(directory):
    source,cfg=read();target=Path(directory)/'codex-home';target.mkdir(mode=0o700)
    selected={k:cfg[k] for k in MODEL_KEYS if k in cfg}
    servers={}
    for name,original in cfg.get('mcp_servers',{}).items():
        if not isinstance(original,dict):raise ValueError('本机 MCP 配置格式无效')
        server={k:original[k] for k in MCP_KEYS if k in original}
        server['default_tools_approval_mode']='prompt' if original.get('default_tools_approval_mode')=='prompt' else 'writes'
        server['tools']={name:{**tool,'approval_mode':'prompt' if tool.get('approval_mode')=='prompt' else 'writes'} for name,tool in original.get('tools',{}).items() if isinstance(tool,dict)}
        servers[name]=server
    selected['mcp_servers']=servers
    selected.update(approval_policy='never',approvals_reviewer='user',sandbox_mode='read-only',notify=[],web_search='disabled')
    # User skills remain in place; only a temporary link is created, never modified.
    if (source/'skills').is_dir():(target/'skills').symlink_to(source/'skills',target_is_directory=True)
    if isinstance(cfg.get('skills'),dict):selected['skills']=cfg['skills']
    for filename in ('auth.json','.credentials.json'):
        if (source/filename).is_file():(target/filename).symlink_to(source/filename)
    config=target/'config.toml';config.write_text('\n'.join(toml(k)+' = '+toml(v) for k,v in selected.items())+'\n');config.chmod(0o600)
    paths=os.environ.get('PATH','/usr/bin:/bin').split(os.pathsep)
    for entry in ('/opt/homebrew/bin','/usr/local/bin',str(Path.home()/'.local/bin')):
        if entry not in paths:paths.append(entry)
    return dict(os.environ,CODEX_HOME=str(target),PATH=os.pathsep.join(paths))
