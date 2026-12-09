import argparse
import fcntl
import os
import signal
import threading
from pathlib import Path

from .server import make_server
from .service import Service
from .runtime import prepare_dws


def main():
    parser = argparse.ArgumentParser(description='钉小助：本地分析、人工审核后发送')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--state-dir', type=Path, default=Path.home()/'Library/Application Support/DingCodeAssistant')
    parser.add_argument('--no-listen', action='store_true', help='只运行本地审核和代码分析，不连接钉钉')
    args = parser.parse_args()
    os.umask(0o077)
    args.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = (args.state_dir/'instance.lock').open('w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.exit(1, '已有实例运行，请打开审核页面或先停止旧实例。\n')
    prepare_dws(args.state_dir)
    service = Service(args.state_dir)
    server = make_server(service, args.port)
    service.start(listen=not args.no_listen)
    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    print(f'审核页面：http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    finally:
        service.stop()
        server.server_close()
        lock.close()


if __name__ == '__main__':
    main()
