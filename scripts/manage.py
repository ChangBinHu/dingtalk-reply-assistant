#!/usr/bin/env python3
"""macOS per-user LaunchAgent management; no root or external service needed."""
import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home()/'Library/Application Support/DingCodeAssistant'
LABEL = 'local.dingcode.assistant'
PLIST = Path.home()/'Library/LaunchAgents'/f'{LABEL}.plist'


def launch_agent():
    paths = [str(Path(sys.executable).parent), '/usr/local/bin', '/opt/homebrew/bin',
             str(Path.home()/'.local/bin'), '/usr/bin', '/bin', '/usr/sbin', '/sbin']
    for command in ('dws', 'codex'):
        found = shutil.which(command)
        if found:
            paths.insert(0, str(Path(found).parent))
    return {'Label': LABEL, 'ProgramArguments': [sys.executable, '-m', 'assistant_app', '--port', '8765'],
            'WorkingDirectory': str(ROOT), 'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 15,
            'ExitTimeOut': 30, 'Umask': 0o077,
            'EnvironmentVariables': {'PATH': ':'.join(dict.fromkeys(paths)), 'PYTHONUNBUFFERED': '1'},
            'StandardOutPath': str(STATE/'service.log'), 'StandardErrorPath': str(STATE/'service-error.log')}


def launchctl(*args, check=True):
    return subprocess.run(['launchctl', *args], check=check, capture_output=True, text=True)


def load_agent(domain):
    # bootout returns before launchd releases the service name; bootstrap may
    # transiently return EIO (5). Bound retries and preserve genuine failures.
    for attempt in range(20):
        result=launchctl('bootstrap', domain, str(PLIST), check=False)
        if result.returncode == 0:
            return
        if result.returncode != 5 or attempt == 19:
            raise RuntimeError('无法加载后台服务: '+result.stderr.strip())
        time.sleep(.25)


def main():
    parser=argparse.ArgumentParser(description='管理钉钉代码助手本地后台服务')
    parser.add_argument('action', choices=['install', 'start', 'stop', 'restart', 'status', 'uninstall'])
    args=parser.parse_args()
    if sys.platform != 'darwin':
        parser.exit(1, '此脚本仅适用于 macOS；其他平台请运行 python3 -m assistant_app。\n')
    domain=f'gui/{os.getuid()}'
    target=f'{domain}/{LABEL}'
    if args.action == 'install':
        for command in ('dws','codex'):
            if not shutil.which(command):
                parser.exit(1, f'缺少命令 {command}，请安装后再运行。\n')
        if PLIST.exists():
            existing=plistlib.loads(PLIST.read_bytes())
            if existing.get('WorkingDirectory') != str(ROOT):
                parser.exit(1, '同名服务来自其他目录，请先检查现有 LaunchAgent。\n')
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        STATE.chmod(0o700)
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps(launch_agent()))
        PLIST.chmod(0o600)
        launchctl('bootout', target, check=False)
        load_agent(domain)
        print('已安装并启动，登录电脑时自动运行。审核页面：http://127.0.0.1:8765')
    elif args.action == 'start':
        load_agent(domain)
        print('已启动：http://127.0.0.1:8765')
    elif args.action in ('stop','uninstall'):
        launchctl('bootout', target, check=False)
        if args.action == 'uninstall':
            PLIST.unlink(missing_ok=True)
        print('已停止。配置和历史任务保留在 '+str(STATE))
    elif args.action == 'restart':
        launchctl('bootout', target, check=False)
        load_agent(domain)
        print('已重新启动')
    elif args.action == 'status':
        result=launchctl('print', target, check=False)
        print('后台服务已加载' if result.returncode==0 else '后台服务未加载')
        try:
            with urllib.request.urlopen('http://127.0.0.1:8765/api/state', timeout=3) as response:
                state=json.load(response)
            print(json.dumps(state['status'], ensure_ascii=False, indent=2))
        except OSError:
            print('审核页面未就绪')


if __name__ == '__main__':
    main()
