"""Build and launch the local macOS suggestion panel. Never sends messages."""
import argparse
import plistlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path.home() / 'Applications/DingCodeFloating.app'
BINARY = APP / 'Contents/MacOS/DingCodeFloating'


def build():
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    info = {'CFBundleIdentifier': 'local.dingcode.floating', 'CFBundleName': '钉钉悬浮助手',
            'CFBundleExecutable': BINARY.name, 'CFBundlePackageType': 'APPL',
            'CFBundleShortVersionString': '0.1.0', 'CFBundleVersion': '1', 'LSUIElement': True,
            'NSHighResolutionCapable': True, 'LSMinimumSystemVersion': '13.0'}
    (APP / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    subprocess.run(['swiftc', str(ROOT/'native/Policy.swift'), str(ROOT/'native/FloatingAssistant.swift'),
                    '-o', str(BINARY)], check=True)
    subprocess.run(['codesign', '--force', '--sign', '-', str(APP)], check=True)
    print(APP)


def main():
    parser = argparse.ArgumentParser(description='钉钉本机悬浮助手')
    parser.add_argument('action', choices=['build', 'start', 'probe', 'test'])
    args = parser.parse_args()
    if args.action == 'build':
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


if __name__ == '__main__':
    main()
