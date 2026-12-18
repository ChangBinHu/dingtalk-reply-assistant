"""Build and launch the local macOS suggestion panel. Never sends messages."""
import argparse
import plistlib
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path.home() / 'Applications/DingCodeFloating.app'
BINARY = APP / 'Contents/MacOS/DingCodeFloating'


SIGNING = Path.home() / 'Library/Application Support/DingCodeAssistant/signing.json'
CERT_NAME = 'DingCode Floating Local Signing'


def signing_requirement(fingerprint, *, backend=False):
    if not isinstance(fingerprint, str) or not re.fullmatch(r'[A-F0-9]{40}', fingerprint):
        raise ValueError('需要固定签名证书 SHA-1，不允许临时签名')
    identifier = 'local.dingcode.floating.backend' if backend else 'local.dingcode.floating'
    return 'designated => identifier "'+identifier+'" and certificate leaf = H"'+fingerprint+'"'


def init_signing():
    if SIGNING.exists():
        signing_requirement(json.loads(SIGNING.read_text())['fingerprint'])
        print('保留已有签名身份，不重新生成证书')
        return
    existing = subprocess.run(['security','find-certificate','-c',CERT_NAME,'-Z'], capture_output=True)
    if existing.returncode == 0:
        raise RuntimeError('钥匙串已有同名证书，请恢复 signing.json；不能重新生成身份')
    keychain = subprocess.check_output(['security','default-keychain','-d','user'],text=True).strip().strip('"')
    with tempfile.TemporaryDirectory(prefix='dingcode-signing-') as temp:
        temp=Path(temp)
        conf=temp/'certificate.cnf'
        conf.write_text('[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN='+CERT_NAME+'\n[ext]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=critical,codeSigning\n')
        subprocess.run(['openssl','req','-new','-x509','-newkey','rsa:3072','-nodes','-days','3650',
                        '-config',str(conf),'-keyout',str(temp/'key.pem'),'-out',str(temp/'cert.pem')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        os.chmod(temp/'key.pem',0o600)
        subprocess.run(['openssl','x509','-in',str(temp/'cert.pem'),'-outform','DER','-out',str(temp/'cert.der')],check=True)
        fingerprint=hashlib.sha1((temp/'cert.der').read_bytes()).hexdigest().upper()
        password=secrets.token_hex(24)
        password_file=temp/'password'
        password_file.write_text(password);password_file.chmod(0o600)
        subprocess.run(['openssl','pkcs12','-export','-legacy','-inkey',str(temp/'key.pem'),'-in',str(temp/'cert.pem'),
                        '-macalg','sha1','-keypbe','PBE-SHA1-3DES','-certpbe','PBE-SHA1-3DES',
                        '-name',CERT_NAME,'-out',str(temp/'identity.p12'),'-passout','file:'+str(password_file)],check=True)
        imported=subprocess.run(['security','import',str(temp/'identity.p12'),'-k',keychain,'-P',password,'-x','-T','/usr/bin/codesign'],capture_output=True)
        if imported.returncode:
            raise RuntimeError('签名证书导入失败，安装版本未修改')
        SIGNING.parent.mkdir(parents=True,exist_ok=True)
        SIGNING.write_text(json.dumps({'fingerprint':fingerprint,'keychain':keychain},indent=2)+'\n')
        SIGNING.chmod(0o600)
        print('固定本机代码签名身份已存入登录钥匙串；未修改系统证书信任')


def build():
    if not SIGNING.exists():
        raise RuntimeError('请先运行 python3 scripts/floating.py init-signing；不再回退到临时签名')
    identity=json.loads(SIGNING.read_text())
    requirement=signing_requirement(identity['fingerprint'])
    # Build and verify away from the installed app. A compiler/signing failure
    # must not damage the existing executable or its authorization identity.
    APP.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.dingcode-build-',dir=APP.parent) as temp:
        staged=Path(temp)/APP.name
        binary=staged/'Contents/MacOS'/BINARY.name
        binary.parent.mkdir(parents=True)
        resources=staged/'Contents/Resources'
        resources.mkdir()
        shutil.copyfile(ROOT/'assets/AppIcon.icns', resources/'AppIcon.icns')
        shutil.copyfile(ROOT/'assets/DingOrbit.png', resources/'DingOrbit.png')
        info = {'CFBundleIdentifier': 'local.dingcode.floating', 'CFBundleName': '钉小助', 'CFBundleDisplayName': '钉小助',
                'CFBundleIconFile': 'AppIcon.icns',
                'CFBundleExecutable': BINARY.name, 'CFBundlePackageType': 'APPL',
                'CFBundleShortVersionString': '0.2.0', 'CFBundleVersion': '3', 'LSUIElement': True,
                'NSHighResolutionCapable': True, 'LSMinimumSystemVersion': '13.0'}
        (staged/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
        subprocess.run(['swiftc', str(ROOT/'native/Policy.swift'), str(ROOT/'native/MousePassthrough.swift'), str(ROOT/'native/FloatingAssistant.swift'),str(ROOT/'native/DesktopAssistant.swift'),str(ROOT/'native/BackendLauncher.swift'),'-o',str(binary)],check=True)
        subprocess.run(['codesign','--force','--sign',identity['fingerprint'],'--keychain',identity['keychain'],
                        '--requirements','='+requirement,'--timestamp=none',str(staged)],check=True)
        subprocess.run(['codesign','--verify','--strict','-R','='+requirement.split('=>',1)[1],str(staged)],check=True)
        installed=APP.exists()
        backup=APP.with_name(APP.name+'.previous')
        if backup.exists():
            raise RuntimeError('发现上次更新备份，请检查后恢复；不会覆盖备份')
        if installed:
            subprocess.run(['pkill','-TERM','-f','^'+re.escape(str(BINARY))+'$'],check=False)
            APP.rename(backup)
        try:
            staged.rename(APP)
        except BaseException:
            if installed:
                backup.rename(APP)
            raise
        if installed:
            shutil.rmtree(backup)
    print(APP)


def main():
    parser = argparse.ArgumentParser(description='钉钉本机悬浮助手')
    parser.add_argument('action', choices=['init-signing', 'build', 'start', 'probe', 'test'])
    args = parser.parse_args()
    if args.action == 'init-signing':
        init_signing()
    elif args.action == 'build':
        build()
    elif args.action == 'start':
        if not BINARY.exists():
            build()
        subprocess.run(['open', str(APP)], check=True)
    elif args.action == 'probe':
        if not BINARY.exists():
            build()
        subprocess.run([str(BINARY), '--probe'], check=True)
    else:
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            test = str(Path(temp)/'policy-tests')
            subprocess.run(['swiftc', str(ROOT/'native/Policy.swift'), str(ROOT/'native/PolicyTests.swift'), '-o', test], check=True)
            subprocess.run([test], check=True)
            subprocess.run(['swiftc', str(ROOT/'native/MousePassthrough.swift'), str(ROOT/'native/MousePassthroughTests.swift'), '-o', test], check=True)
            subprocess.run([test, str(ROOT/'assets/DingOrbit.png')], check=True)


if __name__ == '__main__':
    main()
