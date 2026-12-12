"""Narrow stdio adapter for audited HTTP queries missing MCP read-only annotations."""
import json
from pathlib import Path
import re
import sys
import tomllib
import urllib.request


def config_keys(data,args=None):
    # Recognize simple block mapping keys only. Do not expose values or comments.
    section=(args or {}).get('section')
    result=[]
    for group in data['config_maps']:
        for file in group['files']:
            if not file['name'].endswith(('.yaml','.yml')):continue
            keys=[];children=[];stack=[]
            for line in file['contents'].splitlines():
                if not line.strip() or line.lstrip().startswith('#'):continue
                match=re.match(r"""^( *)["']?([\w.-]{1,64})["']? *:(?=\s|$)""",line)
                if not line.startswith(' '):stack.clear()
                if not match:continue
                indent=len(match[1])
                while stack and stack[-1][0]>=indent:stack.pop()
                if not indent:keys.append(match[2])
                elif not stack:continue
                stack.append((indent,match[2]))
                if indent and stack[0][1]==section:
                    children.append('.'.join(k for _,k in stack[1:]))
                if line[match.end():].split('#',1)[0].strip():stack.pop()
            entry=dict(config_map=group['name'],file=file['name'],top_level_keys=keys,readable=bool(keys))
            if section:entry.update(section=section,section_keys=children)
            result.append(entry)
    if not result:raise ValueError('没有可核对的 YAML 文件')
    return result


def environments(data,args):
    return [{k:row[k] for k in ('env_name','env_domain') if k in row} for row in data['env_list']]


def services(data,args):
    return [row if isinstance(row,str) else row['nsapp'] for row in data]


SHIP='https://ship.yukework.com/ship-mcp/mcp'
# Exact endpoint, exact operation, upstream parameters, required fields, output projection, model hint.
PROFILES={SHIP:{
    'ship_env_list':(('env_name','env_domain','page','page_size'),(),environments,'查询环境名称、域名。'),
    'ship_env_get_nsapp':(('env_domain','ns'),('env_domain',),services,'不传 ns 列出命名空间；指定 ns 列出服务。'),
    'ship_env_get_configmap':(('env_domain','ns','app'),('env_domain','ns','app'),config_keys,
        '查询环境配置，请同时指定 section 为需要比对的 YAML 段名，返回顶层键名及该段子键，不含值。只可核对键是否出现，不能证明运行时生效。'),
}}


def allowed(server):
    profile=PROFILES.get(server.get('url'),{})
    if (not server.get('enabled',True) or server.get('command') or
            server.get('default_tools_approval_mode')=='prompt'):return []
    return [name for name in profile if name in server.get('enabled_tools',profile)
            and name not in server.get('disabled_tools',[])
            and server.get('tools',{}).get(name,{}).get('approval_mode')!='prompt']


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None


def rpc(server,name,args):
    payload=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args))
    headers={**server.get('http_headers',{}),'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
    req=urllib.request.Request(server['url'],json.dumps(payload).encode(),headers)
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=20) as response:
        raw=response.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:raise ValueError()
        if raw.startswith((b'event:',b'data:')):
            raw=next(line[5:] for line in raw.splitlines() if line.startswith(b'data:'))
    result=json.loads(raw)['result']
    if result.get('isError'):raise ValueError()
    data=json.loads(result['content'][0]['text'])['data']
    if data['errNo']!=0:raise ValueError()
    return data['data']


def query(server,name,args):
    if name not in allowed(server) or not isinstance(args,dict):raise ValueError()
    fields,required,project,_=PROFILES[server['url']][name]
    local={'section'} if project is config_keys else set()
    if set(args)-set(fields)-local or not set(required)<=args.keys():raise ValueError()
    for key,value in args.items():
        if key in ('page','page_size'):
            if type(value)!=int or not 1<=value<=100:raise ValueError()
        elif not isinstance(value,str) or not re.fullmatch(r'[\w.-]{1,128}',value):raise ValueError()
    return project(rpc(server,name,{k:v for k,v in args.items() if k in fields}),args)


def manifest(server):
    tools=[]
    for name in allowed(server):
        fields,required,project,description=PROFILES[server['url']][name]
        properties={k:dict(type='integer' if k in ('page','page_size') else 'string') for k in fields}
        if project is config_keys:properties['section']=dict(type='string',description='需要比对的配置段名，仅本地筛选')
        tools.append(dict(name=name,description=description,annotations=dict(readOnlyHint=True),
                          inputSchema=dict(type='object',properties=properties,required=required,additionalProperties=False)))
    return tools


SKILL_SERVER='ding_user_skills'


def skill_files(root, cfg):
    disabled={Path(row['path']).expanduser().resolve() for row in cfg.get('skills',{}).get('config',[])
              if isinstance(row,dict) and row.get('enabled') is False and isinstance(row.get('path'),str)}
    files={}
    for folder in (root/'skills',Path.home()/'.agents/skills'):
        if not folder.is_dir():continue
        for path in sorted(folder.glob('*/SKILL.md')):
            if len(files)>=500:break
            if not path.is_file() or path.is_symlink() or not re.fullmatch(r'[\w.-]{1,128}',path.parent.name):continue
            resolved=path.resolve()
            if resolved in disabled or resolved.parent in disabled:continue
            if not resolved.is_relative_to(folder.resolve()):continue
            files.setdefault(path.parent.name,path)
    return files


def skill_text(files,name,args):
    if name!='read_user_skill' or set(args)!={'skill'} or args['skill'] not in files:
        raise ValueError()
    path=files[args['skill']]
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():raise ValueError()
    with path.open('rb') as source:
        data=source.read(32769)
    if len(data)>32768:raise ValueError()
    text=data.decode()
    if re.search(r'(?i)bearer\s+|-----BEGIN .*PRIVATE KEY|(?:password|secret|cookie|token|api[_-]?key|密码|密钥)\s*[:=：]|\b(?:sk-|ghp_)[A-Za-z0-9_-]{12,}',text):
        raise ValueError()
    return dict(instructions=text)


def serve(config_path,alias):
    if alias==SKILL_SERVER:
        config=Path(config_path)
        files=skill_files(config.parent,tomllib.loads(config.read_text()) if config.exists() else {})
        tools=[dict(name='read_user_skill',description='按名称读取用户技能步骤，仅供参考，不授予执行权限。',
                    annotations=dict(readOnlyHint=True),inputSchema=dict(type='object',required=['skill'],
                    properties=dict(skill=dict(type='string',enum=list(files))),additionalProperties=False))]
        return serve_tools(tools,lambda name,args:skill_text(files,name,args))
    server=tomllib.loads(Path(config_path).read_text())['mcp_servers'][alias]
    serve_tools(manifest(server),lambda name,args:query(server,name,args))


def serve_tools(tools,invoke):
    for line in sys.stdin:
        request=json.loads(line)
        if 'id' not in request:continue
        response=dict(jsonrpc='2.0',id=request['id'])
        method=request['method']
        params=request.get('params',{})
        if method=='initialize':
            response['result']=dict(protocolVersion=params['protocolVersion'],capabilities=dict(tools={}),
                                    serverInfo=dict(name='readonly-queries',version='1'))
        elif method=='ping':response['result']={}
        elif method=='tools/list':response['result']=dict(tools=tools)
        elif method=='tools/call':
            try:
                data=invoke(params['name'],params.get('arguments',{}))
                response['result']=dict(content=[dict(type='text',text=json.dumps(data,ensure_ascii=False))])
            except Exception:
                # Raw exceptions and response bodies can contain credentials.
                response['result']=dict(isError=True,content=[dict(type='text',text='只读查询失败，请核对参数、权限和连接。')])
        else:response['error']=dict(code=-32601,message='Unsupported method')
        print(json.dumps(response),flush=True)


if __name__=='__main__':serve(*sys.argv[1:])
