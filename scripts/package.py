#!/usr/bin/env python3
"""Build an isolated distributable App/DMG; never replaces the local installation."""
import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.bundle_dws import bundle as bundle_dws
from scripts.bundle_codex import bundle as bundle_codex
WEB_FILES = ('index.html', 'app.js', 'style.css')
MACH_MAGICS = {b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe'}


def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def validate_version(version):
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-zA-Z0-9.]+)?', version):
        raise ValueError('版本格式应为 0.3.0 或 0.3.0-preview.1')
    return version


def validate_release(release, identity, profile):
    if release and (not identity.startswith('Developer ID Application: ') or not profile):
        raise ValueError('正式包必须提供 Developer ID Application 证书名称及 notarytool 钥匙串 profile；不支持自签名或跳过公证')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def smoke_backend(binary, root):
    """Real frozen process, clean HOME/state/PATH, no login or message access."""
    state=root/'smoke-state';home=root/'smoke-home';home.mkdir()
    port=free_port()
    env={'HOME':str(home), 'PATH':'/usr/bin:/bin', 'TMPDIR':str(root), 'LANG':'en_US.UTF-8'}
    log=root/'smoke.log'
    with log.open('w') as output:
        process=subprocess.Popen([str(binary),'--port',str(port),'--state-dir',str(state),'--no-listen'],
                                 env=env,cwd=home,stdout=output,stderr=output)
        try:
            base=f'http://127.0.0.1:{port}'
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError('内置后台启动失败：'+log.read_text()[-2000:])
                try:
                    with urllib.request.urlopen(base+'/api/health',timeout=1) as response:
                        health=json.load(response)
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('内置后台启动超时')
            assert health=={'product':'DingCodeAssistant','protocol':1}
            with urllib.request.urlopen(base+'/api/state') as response:
                value=json.load(response)
            assert value['config']['projects']==[]
            assert not value['config']['listen_at'] and value['config']['private_mode']=='off'
            assert value['status']['listeners']==[]
            with urllib.request.urlopen(base+'/api/setup') as response:
                setup=json.load(response)
            dws=next(x for x in setup['dependencies'] if x['name']=='dws')
            assert dws['installed'] and dws['bundled']
            assert setup['auth']['status']=='unchecked'
            codex=next(x for x in setup['dependencies'] if x['name']=='codex')
            assert codex['installed'] and codex['bundled']
            assert next(x for x in setup['dependencies'] if x['name']=='git')['optional']
            for _ in range(100):
                if not setup['codex_auth']['busy']:break
                time.sleep(.1)
                with urllib.request.urlopen(base+'/api/setup') as response:setup=json.load(response)
            assert setup['codex_auth']['action']=='check'
            assert setup['codex_auth']['status']=='unauthenticated'
            codex_binary=binary.parent.parent/'tools/codex'
            run(codex_binary,'--version',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            checked=subprocess.run([str(codex_binary),'login','status'],env=env,capture_output=True,timeout=20)
            assert checked.returncode!=0, '安装包不能携带 Codex 登录凭据'
            runtime_tools=list((state/'runtime/dws').glob('*/dws'))
            assert len(runtime_tools)==1
            run(runtime_tools[0],'--help',env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for path in ('/', '/app.js', '/style.css'):
                with urllib.request.urlopen(base+path) as response:
                    assert response.status==200 and len(response.read())>100
            with urllib.request.urlopen(base+'/api/tasks') as response:
                assert json.load(response)==[]
        finally:
            process.terminate()
            try: process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill();process.wait();raise
    if process.returncode!=0:
        raise RuntimeError('内置后台未正常退出')
    print('PASS: clean-state frozen backend, Web assets, empty data, graceful stop',flush=True)


def licenses(destination):
    destination.mkdir(parents=True)
    shutil.copytree(ROOT/'packaging/licenses',destination/'upstream',dirs_exist_ok=True)
    # Python's license() text includes the PSF license and incorporated notices.
    import builtins
    builtins.license._Printer__setup()
    (destination/'Python.txt').write_text('\n'.join(builtins.license._Printer__lines)+'\n')
    for name in ('pyinstaller','altgraph','macholib'):
        distribution=importlib.metadata.distribution(name)
        for file in distribution.files or []:
            if '/licenses/' in str(file):
                source=Path(distribution.locate_file(file))
                if source.is_file():
                    shutil.copyfile(source,destination/(name+'-'+source.name))
    # Homebrew Python may link these libraries; include their upstream notices.
    for prefix in (Path('/opt/homebrew/opt'),Path('/usr/local/opt')):
        for name in ('python@'+platform.python_version().rsplit('.',1)[0], 'openssl@3', 'sqlite', 'xz', 'bzip2', 'zlib', 'zstd', 'libffi', 'mpdecimal', 'expat', 'readline', 'gettext'):
            directory=prefix/name
            if not directory.exists(): continue
            for pattern in ('LICENSE*','COPYING*','NOTICE*'):
                for source in directory.glob(pattern):
                    if source.is_file(): shutil.copyfile(source,destination/(name+'-'+source.name))


def notarize(path, profile):
    run('xcrun','notarytool','submit',path,'--keychain-profile',profile,'--wait','--output-format','json')
    # staple/validate fail closed even if notarytool exits zero for a rejected submission.


def smoke_conflict(harness, binary, root):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class OtherService(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            self.send_response(404);self.end_headers()
    server=HTTPServer(('127.0.0.1',0),OtherService)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        state=root/'conflict-state'
        run(harness,binary,state,str(server.server_port),'reject')
        if state.exists(): raise RuntimeError('端口冲突时不应启动后台或创建数据')
    finally:
        server.shutdown();server.server_close();thread.join()


def backend_sign(sign, identity):
    # PyInstaller otherwise derives an identifier from the changing Mach-O UUID.
    identifier = 'local.dingcode.floating.backend'
    if identity is None:
        return [*sign, '--identifier', identifier]
    from scripts.floating import signing_requirement
    fingerprint = identity['fingerprint']
    requirement = signing_requirement(fingerprint,backend=True)
    return ['codesign','--force','--sign',fingerprint,'--keychain',identity['keychain'],
            '--timestamp=none','--identifier',identifier,'--requirements','='+requirement]


def reuse_helper(source,dest,requirement):
    if source.is_symlink() or not source.is_file():
        return False
    shutil.copyfile(source,dest)
    dest.chmod(0o755)
    check=subprocess.run(['codesign','--verify','--strict','-R','='+requirement,dest],
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if check.returncode:
        dest.unlink()
        return False
    return True


def build_helper(helper,local_identity,release_identity):
    from scripts.floating import APP,signing_requirement
    src=ROOT/'native/DingCodeKeychain.c'
    identifier='local.dingcode.floating.keychain'
    if local_identity:
        # Bind the source revision into the signed identifier. Only reuse a
        # matching component from this machine, never an unsigned build cache.
        fingerprint=local_identity['fingerprint']
        signing_requirement(fingerprint)
        identifier+='.'+platform.machine()+'.'+hashlib.sha256(src.read_bytes()).hexdigest()
        requirement=f'identifier "{identifier}" and certificate leaf = H"{fingerprint}"'
        previous=APP/'Contents/Resources/backend'/helper.name
        if reuse_helper(previous,helper,requirement):
            return
        signing=['--sign',fingerprint,'--keychain',local_identity['keychain'],'--timestamp=none']
    else:
        signing=['--sign',release_identity,'--timestamp']
    run('clang','-O2','-Wno-deprecated-declarations',src,
        '-framework','Security','-framework','CoreFoundation','-o',helper)
    run('codesign','--force',*signing,'--options','runtime','--identifier',identifier,helper)
    run('codesign','--verify','--strict',helper)


def build(args):
    validate_version(args.version);validate_release(args.release,args.identity,args.notary_profile)
    if sys.platform!='darwin': raise ValueError('仅支持在 macOS 上构建')
    if importlib.metadata.version('pyinstaller')!='6.22.0':
        raise ValueError('请使用 packaging/requirements.txt 中固定的构建依赖')
    arch=platform.machine()
    minimum=platform.mac_ver()[0].split('.')[0]+'.0'
    channel='release' if args.release else 'preview'
    output=ROOT/'dist'/f'钉小助-{args.version}-{arch}-{channel}'
    if output.exists(): raise ValueError('输出目录已存在；请更换版本或检查后手动移走旧产物')
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix='dingcode-package-') as temp:
        temp=Path(temp);web=temp/'web';web.mkdir()
        for name in WEB_FILES: shutil.copyfile(ROOT/'web'/name,web/name)
        local_identity=None
        if not args.release and '.local.' in args.version:
            from scripts.floating import SIGNING
            if SIGNING.exists():
                local_identity=json.loads(SIGNING.read_text())
        # Ad-hoc builds cannot authenticate a caller by certificate.
        helper=temp/'DingCodeKeychain'
        digest=''
        if local_identity or args.release:
            build_helper(helper,local_identity,args.identity)
            digest=hashlib.sha256(helper.read_bytes()).hexdigest()
        (temp/'ding_keychain_build.py').write_text(f'DIGEST = {digest!r}\n')
        command=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir',
                 '--name','DingCodeBackend','--paths',str(ROOT),'--paths',str(temp),'--hidden-import','ding_keychain_build','--distpath',str(temp/'frozen'),
                 '--workpath',str(temp/'work'),'--specpath',str(temp),
                 '--add-data',str(web)+':web','--exclude-module','tkinter',
                 '--exclude-module','unittest','--exclude-module','pydoc']
        if args.release: command+=['--codesign-identity',args.identity]
        command.append(str(ROOT/'scripts/backend_entry.py'))
        run(*command,cwd=ROOT)
        appname='钉小助.app' if args.release else '钉小助测试版.app'
        app=output/appname;contents=app/'Contents';resources=contents/'Resources'
        macos=contents/'MacOS';macos.mkdir(parents=True);resources.mkdir()
        shutil.copyfile(ROOT/'assets/AppIcon.icns',resources/'AppIcon.icns')
        shutil.copyfile(ROOT/'assets/DingOrbit.png',resources/'DingOrbit.png')
        shutil.copytree(temp/'frozen/DingCodeBackend',resources/'backend',symlinks=True)
        licenses(resources/'ThirdPartyNotices')
        dws_metadata=bundle_dws(resources,arch)
        codex_metadata=bundle_codex(resources,arch)
        shutil.copyfile(ROOT/'docs/distribution.md',resources/'安装说明.md')
        binary=macos/'DingCodeFloating'
        run('swiftc','-O','-target',f'{arch}-apple-macosx{minimum}',
            *[ROOT/'native'/name for name in ('Policy.swift','MousePassthrough.swift','BackendLauncher.swift','FloatingAssistant.swift','DesktopAssistant.swift')],'-o',binary)
        info={'CFBundleIdentifier':'local.dingcode.floating' if args.release else 'local.dingcode.preview',
              'CFBundleIconFile':'AppIcon.icns',
              'CFBundleName':'钉小助' if args.release else '钉小助测试版','CFBundleDisplayName':'钉小助' if args.release else '钉小助测试版',
              'CFBundleExecutable':'DingCodeFloating','CFBundlePackageType':'APPL',
              'CFBundleShortVersionString':args.version.split('-')[0],'CFBundleVersion':args.version.split('-')[0],
              'LSUIElement':True,'NSHighResolutionCapable':True,'LSMinimumSystemVersion':minimum}
        (contents/'Info.plist').write_bytes(plistlib.dumps(info))
        metadata=dict(version=args.version,architecture=arch,minimum_macos=minimum,channel=channel,
                      python=platform.python_version(),pyinstaller=importlib.metadata.version('pyinstaller'),dws=dws_metadata,codex=codex_metadata)
        (resources/'build.json').write_text(json.dumps(metadata,indent=2)+'\n')
        sign=['codesign','--force','--sign',args.identity if args.release else '-']
        sign+=['--timestamp','--options','runtime'] if args.release else ['--timestamp=none']
        backend=resources/'backend/DingCodeBackend'
        # Sign nested Mach-O files explicitly; --deep signing skips resource binaries.
        for file in sorted(resources.rglob('*'),key=lambda p:len(p.parts),reverse=True):
            if file.is_file() and not file.is_symlink():
                with file.open('rb') as stream: magic=stream.read(4)
                if magic in MACH_MAGICS:
                    run(*(backend_sign(sign,local_identity) if file==backend else sign),file)
        for framework in resources.rglob('*.framework'): run(*sign,framework)
        if digest:
            # Copy after the signing pass so the pinned bytes remain unchanged.
            shutil.copy2(helper,backend.with_name(helper.name))
            run(backend,'--probe-keychain-component')
        run(*sign,app)
        run('codesign','--verify','--deep','--strict',app)
        run('lipo',binary,'-verify_arch',arch)
        run('lipo',backend,'-verify_arch',arch)
        smoke_backend(backend,temp)
        run('codesign','--verify','--deep','--strict',app)
        harness=temp/'backend-tests'
        run('swiftc',ROOT/'native/BackendLauncher.swift',ROOT/'native/BackendLauncherTests.swift','-o',harness)
        run(harness,backend,temp/'lifecycle-state',str(free_port()),env=dict(os.environ,HOME=str(temp/'smoke-home')))
        smoke_conflict(harness,backend,temp)
        if args.release:
            archive=temp/'notarize.zip';run('ditto','-c','-k','--keepParent',app,archive)
            notarize(archive,args.notary_profile)
            run('xcrun','stapler','staple',app);run('xcrun','stapler','validate',app)
            run('spctl','--assess','--type','execute','--verbose=2',app)
        volume=temp/'volume';volume.mkdir()
        run('ditto',app,volume/appname)
        (volume/'Applications').symlink_to('/Applications')
        shutil.copyfile(ROOT/'docs/distribution.md',volume/'安装说明.md')
        dmg=output/(output.name+'.dmg')
        run('hdiutil','create','-volname','钉小助 '+channel,'-srcfolder',volume,'-format','UDZO',dmg)
        if args.release:
            run(*sign,dmg);notarize(dmg,args.notary_profile)
            run('xcrun','stapler','staple',dmg);run('xcrun','stapler','validate',dmg)
        (output/'SHA256SUMS').write_text(hashlib.sha256(dmg.read_bytes()).hexdigest()+'  '+dmg.name+'\n')
        (output/'build.json').write_text(json.dumps(dict(metadata,notarized=args.release,smoke_test='passed'),indent=2)+'\n')
        print(dmg,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version',required=True)
    parser.add_argument('--release',action='store_true')
    parser.add_argument('--identity',default='')
    parser.add_argument('--notary-profile',default='')
    args=parser.parse_args()
    try: build(args)
    except (ValueError, RuntimeError) as exc: parser.exit(1,str(exc)+'\n')


if __name__=='__main__': main()
