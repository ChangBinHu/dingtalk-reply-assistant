"""Native directory selection for the authenticated local settings page."""
import json
import os
import subprocess
import threading
from pathlib import Path


LOCK = threading.Lock()


def choose_directory(initial):
    if not isinstance(initial, str) or len(initial) > 4096 or '\0' in initial:
        raise ValueError('目录格式不正确')
    binary = Path(os.environ.get('DINGCODE_APP_BINARY') or
                  Path.home()/'Applications/DingCodeFloating.app/Contents/MacOS/DingCodeFloating')
    if not binary.is_file():
        raise ValueError('请先安装本机悬浮助手，或手动输入目录')
    if not LOCK.acquire(blocking=False):
        raise ValueError('目录选择窗口已打开，请先完成选择')
    try:
        result = subprocess.run([str(binary), '--choose-directory', initial], capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise ValueError('无法打开目录选择窗口，请重试或手动输入')
        value = json.loads(result.stdout)
        path = value.get('path')
        if path is None:
            return {'path': None}
        if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_dir():
            raise ValueError('请选择有效的本地目录')
        return {'path': str(Path(path).resolve())}
    except subprocess.TimeoutExpired:
        raise ValueError('目录选择已超时，请重新点击选择目录') from None
    except (OSError, json.JSONDecodeError, AttributeError):
        raise ValueError('目录选择失败，请重试或手动输入') from None
    finally:
        LOCK.release()
