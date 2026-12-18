"""Local Playwright credentials. Never return secrets through the HTTP API."""
import ctypes as ct
import re
import subprocess
import sys
import threading


class BrowserError(ValueError):
    pass


def parse_token(value):
    token=value.strip().removeprefix('PLAYWRIGHT_MCP_EXTENSION_TOKEN=')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{43}',token):
        raise BrowserError('格式不正确，请从 Playwright Extension 的 Manage clients 页面复制 Token 整行')
    return token


def prompt_token():
    script = """display dialog "请粘贴 Playwright Extension → Manage clients 中的 Token 整行。连接成功后保存到本机钥匙串。扩展可访问浏览器的登录会话。请勿输入账号密码。" with title "钉小助 · 记住浏览器授权" default answer "" with hidden answer buttons {"取消", "连接并记住"} default button 2 cancel button 1 giving up after 240
return text returned of result"""
    try:
        result=subprocess.run(['/usr/bin/osascript','-e',script],stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,timeout=250)
    except (OSError,subprocess.TimeoutExpired):
        raise BrowserError('无法打开授权框或授权超时') from None
    if result.returncode or not result.stdout.strip():
        raise BrowserError('已取消授权，原设置未改变')
    return parse_token(result.stdout.decode(errors='replace'))


_tokens = {}
_token_lock = threading.Lock()


def keychain(action,value=None,*,service=b'local.dingcode.floating.Playwright'):
    # Serialize initial reads and credential changes. Never cache misses or errors.
    with _token_lock:
        if action == 'read' and service in _tokens:
            return _tokens[service]
        result = _keychain(action,value,service=service)
        if action == 'save':
            _tokens[service] = parse_token(value)
        elif action == 'read' and result:
            _tokens[service] = result
        elif action == 'remove' or (action == 'exists' and not result):
            _tokens.pop(service,None)
        return result


def _keychain(action,value,*,service):
    if sys.platform!='darwin':
        if action in ('exists','read'):return None
        raise BrowserError('仅支持 macOS 钥匙串')
    account=b'Playwright Extension'
    security=ct.CDLL('/System/Library/Frameworks/Security.framework/Security')
    cf=ct.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    item=ct.c_void_p()
    buf=ct.c_void_p()
    size=ct.c_uint32()
    fields=(None,len(service),service,len(account),account)
    read=action=='read'
    try:
        code=security.SecKeychainFindGenericPassword(*fields,ct.byref(size) if read else None,
                                                     ct.byref(buf) if read else None,ct.byref(item))
        if code not in (0,-25300):
            raise BrowserError('无法访问浏览器授权，请检查登录钥匙串')
        found=code==0
        if action=='exists':return found
        if action=='read':
            return parse_token(ct.string_at(buf,size.value).decode(errors='replace')) if found else None
        if action=='save':
            data=parse_token(value).encode()
            if found:
                code=security.SecKeychainItemModifyAttributesAndData(item,None,len(data),data)
            else:
                code=security.SecKeychainAddGenericPassword(*fields,len(data),data,None)
        elif action=='remove':
            if not found:return
            code=security.SecKeychainItemDelete(item)
        else:raise BrowserError('不支持的钥匙串操作')
        if code:raise BrowserError('无法更新钥匙串，请检查访问权限')
    finally:
        if buf.value:security.SecKeychainItemFreeContent(None,buf)
        if item.value:cf.CFRelease(item)
