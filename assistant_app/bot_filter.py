"""Ignore verified robot senders, never infer identity from display names."""
import json
import subprocess
import threading
import time
from .dingtalk import prefix


def find_bot_ids(profile, name):
    ids = set()
    cursor = ''
    seen = set()
    # Bound pagination; an incomplete result must not become a negative cache hit.
    for _ in range(10):
        args = prefix(profile)+['chat', 'bot', 'find', '--query', name, '--limit', '100', '--format', 'json']
        if cursor:
            args += ['--cursor', cursor]
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        data = json.loads(result.stdout) if result.returncode == 0 else {}
        if data.get('success') is not True:
            raise ValueError('无法核对机器人身份')
        page = data.get('result', {})
        ids.update(b['botOpenDingTalkId'] for b in page.get('bots', [])
                   if isinstance(b.get('botOpenDingTalkId'), str))
        if page.get('hasMore') is False:
            return ids
        cursor = page.get('nextCursor')
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
    raise ValueError('机器人查询分页不完整')


class BotFilter:
    def __init__(self, reader=find_bot_ids):
        self.reader = reader
        self.cache = {}
        self.lock = threading.Lock()

    def is_bot(self, message):
        if message.get('source') != 'live':
            return False
        sender = message.get('sender_id') or (message.get('target') if message.get('kind') == 'private' else '')
        profile, name = message.get('profile'), message.get('sender', '').strip()
        if not sender or not profile or not name:
            return False
        key = (profile, sender)
        with self.lock:
            cached = self.cache.get(key)
            if cached and (cached[0] or time.monotonic()-cached[1] < 3600):
                return cached[0]
        try:
            value = sender in self.reader(profile, name)
        except (ValueError, OSError, subprocess.TimeoutExpired, TypeError, KeyError, AttributeError):
            return False
        with self.lock:
            self.cache[key] = (value, time.monotonic())
        return value
