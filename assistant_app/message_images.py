"""Fetch only current-message image resources into a short-lived private directory."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from urllib.parse import urlsplit,parse_qs
from .dingtalk import prefix,conversation_link

MAX_IMAGE=10*1024*1024
MAX_TOTAL=20*1024*1024

def details(task):
    mid=task['event_key'].rsplit(':',1)[-1]
    r=subprocess.run(prefix(task['profile'])+['chat','+messages-mget','--msg-ids',mid,'--no-reactions','--no-threads','--format','json'],capture_output=True,text=True,timeout=30)
    if r.returncode:raise ValueError('消息详情不可读取')
    return json.loads(r.stdout)

def download(args,root):
    proc=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,cwd=root)
    deadline=time.monotonic()+60
    try:
        while proc.poll() is None:
            size=sum(p.stat().st_size for p in root.rglob('*') if p.is_file() and not p.is_symlink())
            if size>MAX_TOTAL or time.monotonic()>deadline:raise ValueError('图片下载超时或超过大小限制')
            time.sleep(.1)
        if proc.returncode:raise ValueError('图片下载失败')
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=2)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()

def image_extension(path):
    with path.open('rb') as f:head=f.read(16)
    if head.startswith(b'\x89PNG\r\n\x1a\n'):return '.png'
    if head.startswith(b'\xff\xd8\xff'):return '.jpg'
    if head.startswith((b'GIF87a',b'GIF89a')):return '.gif'
    if head[:4]==b'RIFF' and head[8:12]==b'WEBP':return '.webp'
    raise ValueError('不是支持的图片')

@contextmanager
def message_images(task):
    images=[];state=dict(status='none',count=0,note='当前消息未附带可识别图片')
    with tempfile.TemporaryDirectory(prefix='ding-images-') as directory:
        root=Path(directory)
        try:
            if task.get('source')=='live':
                data=task.get('_details') or details(task)
                if not isinstance(data,dict) or data.get('complete') is not True or data.get('messagesComplete') is not True:raise ValueError('消息信息不完整')
                messages=data.get('messages',[])
                mid=task['event_key'].rsplit(':',1)[-1]
                if len(messages)!=1 or messages[0].get('messageId')!=mid:raise ValueError('消息不匹配')
                message=messages[0]
                refs=message.get('resourceRefs',[])
                kind=message.get('messageType') or message.get('msgType')
                resources=[r for r in refs if isinstance(r,dict) and r.get('resourceIdType')=='mediaId' and isinstance(r.get('resourceId'),str) and r['resourceId']]
                if resources and kind in ('image','picture','richText','richtext'):
                    cid=task['target'] if task['kind']=='group' else parse_qs(urlsplit(conversation_link(task)['url']).query).get('openConversationId',[''])[0]
                    if not cid or message.get('conversationId')!=cid:raise ValueError('图片所属会话不匹配')
                    seen=task.get('_seen_media',set())
                    resources=list({r['resourceId']:r for r in resources if r['resourceId'] not in seen}.values())
                    total=0
                    for index,r in enumerate(resources[:task.get('_image_limit',4)]):
                        path=root/f'image-{index}.bin'
                        try:
                            download(prefix(task['profile'])+['chat','message','download-media','--type','mediaId','--resource-id',r['resourceId'],'--message-id',mid,'--open-conversation-id',cid,'--output',str(path),'--format','json'],root)
                            if path.is_symlink() or not path.is_file():raise ValueError('无图片文件')
                            size=path.stat().st_size
                            if not 0<size<=MAX_IMAGE or total+size>MAX_TOTAL:raise ValueError('图片过大')
                            suffix=image_extension(path);target=path.with_suffix(suffix);path.rename(target)
                            images.append(str(target));total+=size;seen.add(r['resourceId'])
                        except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired):
                            path.unlink(missing_ok=True)
                    complete=len(images)==len(resources)
                    state=dict(status='ready' if complete else 'partial',count=len(images),total=len(resources),
                        note=f'已提供 {len(images)}/{len(resources)} 张图片给模型'+('' if complete else '；部分图片下载失败、格式不支持或超出限制（最多4张，每张10MB，总计20MB），未分析这些图片'))
                elif resources:
                    state=dict(status='unsupported',count=0,note='当前资源不是可识别的图片消息，未分析附件内容')
        except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.TimeoutExpired):
            state=dict(status='unavailable',count=0,note='无法核验或获取当前消息图片；仅按文字分析，未查看图片内容，可重新分析重试')
        yield images,state
