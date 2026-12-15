"""Fixed Playwright MCP client. No model-supplied commands or navigation targets."""
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit, unquote

from .chat_knowledge import SENSITIVE

CLI = Path.home()/'Library/Application Support/DingCodeAssistant/tools/playwright/node_modules/@playwright/mcp/cli.js'
LOCK = threading.Lock()
HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}')
PAGE = re.compile(r'https://'+HOST.pattern+r'/[a-zA-Z0-9_./~-]*(?:#/[a-zA-Z0-9_./~-]*)?')


from .browser_auth import BrowserError, keychain, prompt_token, parse_token

AUTH_LOCK=threading.Lock()


def authorize():
    with AUTH_LOCK:
        token=prompt_token()
        review(credential=token)
        keychain('save',token)
        return dict(remembered=True,message='已验证并保存到本机钥匙串，后续自动连接')


def disconnect():
    with AUTH_LOCK, LOCK:
        keychain('remove')
        return dict(remembered=False,message='已清除本机授权。要让令牌彻底失效，请在扩展中轮换令牌。')


def validate_pages(pages):
    if pages==['*']:return
    if not isinstance(pages, list) or len(pages)>20:
        raise BrowserError('最多允许 20 个只读页面')
    for page in pages:
        if (not isinstance(page,str) or len(page)>500 or not PAGE.fullmatch(page)
                or '..' in page or '/./' in page or page.endswith('/.')):
            raise BrowserError('请使用完整 HTTPS 页面地址，域名小写，不含参数、账号或通配符')


def safe_url(url):
    try:
        parts=urlsplit(url)
        decoded=unquote(url)
        if (len(url)>2048 or parts.scheme not in ('http','https') or not HOST.fullmatch(parts.hostname or '')
                or parts.hostname.endswith(('.localhost','.local')) or parts.username is not None
                or (parts.port is not None and not 1<=parts.port<=65535)
                or re.search(r'[\x00-\x1f\\]|(?:token|secret|cookie|password|session|signature|api.?key|auth|ticket|code)\s*=',decoded,re.I)
                or SENSITIVE.search(decoded)):
            return None
        return parts._replace(path=parts.path or '/').geturl()
    except ValueError:
        return None


def target(text, pages):
    validate_pages(pages)
    urls = set(re.findall(r'https?://[^\s<>，。；、）】\])]+', text))
    if pages==['*']:
        return safe_url(next(iter(urls))) if len(urls)==1 else None
    matches = urls.intersection(pages)
    return next(iter(matches)) if len(matches)==1 else None


def node():
    return shutil.which('node',path=os.environ.get('PATH','')+':/opt/homebrew/bin:/usr/local/bin')


def status():
    try:remembered=bool(keychain('exists'))
    except (OSError,BrowserError):remembered=False
    return dict(installed=bool(node() and CLI.is_file()),remembered=remembered)


def check_page(text,url):
    urls = re.findall(r'^- Page URL: (.+)$', text.split('### Snapshot',1)[0], re.M)
    if urls != [url]:
        raise BrowserError('页面发生跳转或地址无法核对，请确认 Chrome 登录状态和授权地址')


def extract(text,url,*,refs=False):
    check_page(text,url)
    match = re.search(r'^### Snapshot\n```yaml\n(.+?)\n```', text, re.S|re.M)
    if not match:
        raise BrowserError('未取得可读页面，可能仍在加载或页面过大')
    content = match[1].strip()
    if not content or re.search(r'扫码登录|请先登录|登录已失效|sign in to|type=password',content,re.I):
        raise BrowserError('请先在 Chrome 登录目标系统后重试')
    if SENSITIVE.search(content) or re.search(r'(?i)(?:cookie|token|sessionid|signature)\s*[:=]|bearer\s+\S+',content):
        raise BrowserError('页面含疑似凭据，未交给模型')
    if refs:return match[1]
    return re.sub(r' *\[ref=e\d+\]', '',content)


def excerpt(content,goal):
    if '管控单ID' in content and '发单审批' in content:
        # The approval history is several tables away from the identifier.
        rows=content.splitlines()
        keep=set()
        for i,line in enumerate(rows):
            if re.search(r'管控单ID|发单人|创建时间|发单审批|研发复核|审批通过|已审批|待审批|审批拒绝|变更状态|执行成功|执行失败|容器-上线单',line):
                keep.update(range(i,min(i+3,len(rows))))
        return '\n'.join(rows[i][:300] for i in sorted(keep))[:12000]
    # Prefer matching record cells over adjacent, unrelated admin records.
    keys=set(re.findall(r'[a-zA-Z][a-zA-Z0-9_-]{4,}',re.sub(r'https://\S+', '',goal)))
    cells=list(re.finditer(r'(?m)^ *- cell ["\']([^"\'\n]+)["\']',content))
    hits=[m.start() for m in cells if m[1] in keys]
    if hits:
        excerpts=[]
        for pos in hits[:5]:
            start=content.rfind('- row ',0,pos)
            end=content.find('\n',pos)
            next_row=content.find('- row ',pos)
            excerpts.append(content[max(start,pos-250,0):next_row if next_row>pos else max(pos+750,end)])
        return '\n'.join(excerpts)[:12000]
    return content[:12000]


class Session:
    def __init__(self,args,directory,cancelled,credential=None):
        self.credential=credential
        self.args,self.directory,self.cancelled=args,directory,cancelled
        self.buffer=b''
        self.seq=0

    def __enter__(self):
        env={k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG','USER') if k in os.environ}
        token=self.credential or keychain('read')
        if token:env['PLAYWRIGHT_MCP_EXTENSION_TOKEN']=token
        self.p=subprocess.Popen(self.args,cwd=self.directory,stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0,
            env=env)
        try:
            self.rpc('initialize',dict(protocolVersion='2025-06-18',capabilities={},
                clientInfo=dict(name='钉小助',version='1')))
            self.rpc('notifications/initialized',{},notify=True)
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        self.p.stdin.close()
        try:self.p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()

    def __exit__(self,*exc):
        self.close()

    def rpc(self,method,params,notify=False):
        self.seq+=1
        msg=dict(jsonrpc='2.0',method=method,params=params)
        if not notify:msg['id']=self.seq
        self.p.stdin.write((json.dumps(msg)+'\n').encode())
        deadline=time.monotonic()+65
        while not notify:
            if self.cancelled():raise BrowserError('浏览器核查已取消')
            if time.monotonic()>deadline:raise BrowserError('连接超时，请确认 Chrome 扩展授权后重试')
            if b'\n' not in self.buffer:
                if not select.select([self.p.stdout],[],[],0.2)[0]:continue
                chunk=os.read(self.p.stdout.fileno(),65536)
                if not chunk or len(self.buffer)+len(chunk)>2000000:raise BrowserError('浏览器连接中断或响应过大')
                self.buffer+=chunk
                continue
            line,self.buffer=self.buffer.split(b'\n',1)
            event=json.loads(line)
            if event.get('id')!=self.seq:continue
            if 'error' in event:raise BrowserError('Playwright MCP 请求失败')
            return event['result']

    def call(self,name,args):
        result=self.rpc('tools/call',dict(name=name,arguments=args))
        text='\n'.join(c['text'] for c in result['content'] if c.get('type')=='text')
        if result.get('isError') or text.startswith('### Error'):
            if 'Extension not found' in text:raise BrowserError('未发现 Playwright Extension，请在 Google Chrome 中安装并启用')
            raise BrowserError('页面读取失败，请检查 Chrome 扩展授权、网络与页面地址')
        return text


def interact(session,url,term,pages,cancelled,record):
    from .browser_lookup import lookup
    def step(page,kind,ref='',value=''):
        if cancelled():raise BrowserError('浏览器核查已取消')
        if kind=='open':
            check_page(session.call('browser_tabs',dict(action='new',url=page)),page)
        else:
            # A redirect or stale control invalidates the previous selection.
            current=extract(session.call('browser_snapshot',{}),page,refs=True)
            if current!=step.last or current.count('[ref='+ref+']')!=1:
                raise BrowserError('页面或控件已变化，停止本次核查')
            if cancelled():raise BrowserError('浏览器核查已取消')
            if kind=='type':
                session.call('browser_type',dict(target=ref,text=value,submit=False))
            elif kind=='click':
                session.call('browser_click',dict(target=ref))
            else:raise BrowserError('不允许的浏览器操作')
        time.sleep(1.6 if kind=='open' else .8)
        step.last=extract(session.call('browser_snapshot',{}),page,refs=True)
        return step.last
    return lookup(url,term,pages,step,record)


OP_DETAIL=re.compile(r'https://op\.yukework\.com/static/odin/index\.html#/cm/order/detail/(CM[0-9]{5,16})')


def allowed_origins(url):
    origin=urlsplit(url).scheme+'://'+urlsplit(url).netloc
    if OP_DETAIL.fullmatch(url):
        return origin+';https://cgw.op.yukework.com'
    return origin


def network_args(url,browser_pages):
    # SOP lookup pages restrict which records to open, not their subresources.
    if browser_pages==['*']:
        return []
    return ['--allowed-origins',allowed_origins(url)]


def review(url=None,cancelled=lambda:False,*,credential=None,term='',pages=(),record=None,browser_pages=()):
    if url is not None and safe_url(url)!=url:raise BrowserError('网页地址无效或可能包含凭据')
    if not status()['installed']:raise BrowserError('请先安装 Node.js 和 Playwright MCP')
    if not LOCK.acquire(False):raise BrowserError('另一项浏览器核查正在进行，请稍后重试')
    try:
        with tempfile.TemporaryDirectory(prefix='ding-browser-') as directory:
            args=[node(),str(CLI),'--extension','--background','--session-name','钉小助',
                  '--timeout-navigation','20000','--output-dir',directory]
            if url and OP_DETAIL.fullmatch(url):term=''
            if term:args.remove('--background')
            if url:args.extend(network_args(url,browser_pages))
            with Session(args,directory,cancelled,credential) as session:
                if cancelled():raise BrowserError('浏览器核查已取消')
                if url is None:
                    session.call('browser_tabs',{'action':'list'})
                    return 'Chrome 已连接'
                if term:return interact(session,url,term,pages,cancelled,record)
                check_page(session.call('browser_tabs',{'action':'new','url':url}),url)
                time.sleep(1.5)
                if cancelled():raise BrowserError('浏览器核查已取消')
                try:
                    snapshot=session.call('browser_snapshot',{})
                except BrowserError as exc:
                    if cancelled() or '超时' not in str(exc):raise
                    snapshot=session.call('browser_snapshot',{})
                body=extract(snapshot,url)
                op=OP_DETAIL.fullmatch(url)
                if op:
                    for delay in (1,2,3):
                        if op[1] in body and 'Network Error' not in body:break
                        if cancelled():raise BrowserError('浏览器核查已取消')
                        time.sleep(delay)
                        body=extract(session.call('browser_snapshot',{}),url)
                    if op[1] not in body or 'Network Error' in body:
                        raise BrowserError('OP 工单详情未加载，无法核实审批状态')
                return body
    except (OSError,KeyError,TypeError,json.JSONDecodeError):
        raise BrowserError('无法读取 Playwright MCP 响应，请检查安装和连接') from None
    finally:
        LOCK.release()


def historical_page(text, rows, pages, verified):
    """Only reuse a unique, related, previously verified or explicitly listed display page."""
    validate_pages(pages)
    if not pages or re.search(r'https?://',text,re.I):
        return None
    matches=set()
    for body in rows:
        page=target(body,pages)
        if not page or not PAGE.fullmatch(page) or (pages==['*'] and page not in verified):
            continue
        label=re.sub(r'https?://\S+', '',body)
        # Require a meaningful shared phrase outside the URL.
        if any(word.lower() in text.lower() for word in re.findall(
                r'(?=([\u4e00-\u9fff]{4}|[a-zA-Z][\w.-]{4,}))',label)):
            matches.add(page)
    return next(iter(matches)) if len(matches)==1 else None
