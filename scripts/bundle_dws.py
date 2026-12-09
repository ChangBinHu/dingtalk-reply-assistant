"""Pinned official DWS archive; never copies a developer's installed CLI or credentials."""
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
VERSION='1.0.71'
SHA256='9f6a33341bdcdeace1110c5067c0f54ab059037e26fd8b15258ce307c4ac7897'
URL=f'https://github.com/DingTalk-Real-AI/dingtalk-workspace-cli/releases/download/v{VERSION}/dws-darwin-arm64.tar.gz'


def bundle(resources, arch):
    if arch!='arm64':
        raise ValueError('内置 DWS 目前仅验证 macOS arm64 构建')
    cache=ROOT/'.build'/f'dws-{VERSION}'/'dws-darwin-arm64.tar.gz'
    if cache.exists():
        data=cache.read_bytes()
    else:
        with urllib.request.urlopen(URL,timeout=120) as response:
            data=response.read(100_000_001)
    if hashlib.sha256(data).hexdigest()!=SHA256:
        raise ValueError('DWS 官方归档 SHA256 不匹配，停止构建')
    cache.parent.mkdir(parents=True,exist_ok=True)
    if not cache.exists():cache.write_bytes(data)
    tools=resources/'tools';tools.mkdir()
    notices=resources/'ThirdPartyNotices'/'dws';notices.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
        for name,destination in [('dws',tools/'dws'),('LICENSE',notices/'LICENSE'),('NOTICE',notices/'NOTICE')]:
            member=archive.getmember('./'+name)
            if not member.isfile() or member.size>100_000_000:
                raise ValueError('DWS 归档包含非预期文件')
            destination.write_bytes(archive.extractfile(member).read())
    os.chmod(tools/'dws',0o755)
    metadata=dict(version=VERSION,source=URL,archive_sha256=SHA256,license='Apache-2.0')
    (notices/'SOURCE.json').write_text(json.dumps(metadata,indent=2)+'\n')
    return metadata
