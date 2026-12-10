"""Pinned official standalone Codex CLI, without developer credentials or Node."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
VERSION='0.154.0'
SHA256='344310a0a591c1b192e04feff304321a69907c9498baaac331ca7e16ebcef9d7'
URL=f'https://github.com/openai/codex/releases/download/rust-v{VERSION}/codex-aarch64-apple-darwin.tar.gz'
NOTICES={'LICENSE':'d17f227e4df5da1600391338865ce0f3055211760a36688f816941d58232d8dc',
         'NOTICE':'9d71575ecfd9a843fc1677b0efb08053c6ba9fd686a0de1a6f5382fd3c220915'}


def verified_download(name,url,digest,limit):
    cache=ROOT/'.build'/f'codex-{VERSION}'/name
    if cache.exists():data=cache.read_bytes()
    else:
        with urllib.request.urlopen(url,timeout=120) as response:data=response.read(limit+1)
    if len(data)>limit or hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError('Codex 官方文件 SHA256 不匹配，停止构建：'+name)
    cache.parent.mkdir(parents=True,exist_ok=True)
    if not cache.exists():cache.write_bytes(data)
    return data


def bundle(resources,arch):
    if arch!='arm64':raise ValueError('内置 Codex 目前仅验证 macOS arm64')
    data=verified_download('codex-aarch64-apple-darwin.tar.gz',URL,SHA256,200_000_000)
    tools=resources/'tools';tools.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
        members=[x for x in archive.getmembers() if x.name in ('codex-aarch64-apple-darwin','./codex-aarch64-apple-darwin')]
        if len(members)!=1 or not members[0].isfile() or members[0].size>400_000_000:
            raise ValueError('Codex 归档内容不符合预期')
        (tools/'codex').write_bytes(archive.extractfile(members[0]).read())
    (tools/'codex').chmod(0o755)
    notices=resources/'ThirdPartyNotices/codex';notices.mkdir(parents=True)
    for name,digest in NOTICES.items():
        source=f'https://raw.githubusercontent.com/openai/codex/rust-v{VERSION}/{name}'
        (notices/name).write_bytes(verified_download(name,source,digest,100_000))
    metadata=dict(version=VERSION,source=URL,archive_sha256=SHA256,license='Apache-2.0',notices=NOTICES)
    (notices/'SOURCE.json').write_text(json.dumps(metadata,indent=2)+'\n')
    return metadata
