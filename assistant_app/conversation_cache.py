"""Persistent conversation metadata. Reply eligibility is never cached here."""
import json
import os
import tempfile
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor


class ConversationCache:
    def __init__(self, reader, path=None):
        self.reader = reader
        self.path = Path(path) if path else None
        self.lock = threading.Lock()
        self.values = {}
        self.pending = {}
        self.tickets = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='conversation-prefetch')
        self.closed = False
        if self.path:
            try:
                data = json.loads(self.path.read_text())
                for row in data:
                    key = tuple(row['key'])
                    value = row['value']
                    if (len(key) == 3 and all(isinstance(k, str) and k for k in key)
                            and key[1] in ('private', 'group') and isinstance(value.get('url'), str)):
                        self.values[key] = {k: value[k] for k in ('url', 'title') if isinstance(value.get(k), str)}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.values.clear()

    def _save(self):
        if not self.path:
            return
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', dir=self.path.parent, delete=False) as stream:
                temporary = stream.name
                os.chmod(temporary, 0o600)
                json.dump([{'key': k, 'value': v} for k, v in self.values.items()], stream)
            os.replace(temporary, self.path)
        except OSError:
            pass  # Cache persistence is best-effort; never bypass a live check.
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def _key(self, task):
        if (task.get('source') != 'live' or not task.get('profile') or
                task.get('kind') not in ('private', 'group') or not task.get('target')):
            return None
        return (task['profile'], task['kind'], task['target'])

    def _read(self, task, key, ticket):
        try:
            value = self.reader(task)
            with self.lock:
                if self.tickets.get(key) is not ticket or self.closed:
                    raise ValueError('会话缓存已失效，请重试')
                self.values[key] = {k: value[k] for k in ('url', 'title') if isinstance(value.get(k), str)}
                self._save()
            return dict(value)
        except Exception:
            with self.lock:
                if self.tickets.get(key) is ticket:
                    self.values.pop(key, None)
                    self._save()
            raise

    def _future(self, task):
        key = self._key(task)
        if key is None:
            return None
        with self.lock:
            if self.closed or key in self.values:
                return None
            future = self.pending.get(key)
            if future and not future.done():
                return future
            self.pending = {k: f for k, f in self.pending.items() if not f.done()}
            if len(self.pending) >= 2:
                return None
            ticket = object()
            self.tickets[key] = ticket
            future = self.pool.submit(self._read, dict(task), key, ticket)
            self.pending[key] = future
            return future

    def warm(self, task):
        if self._key(task) is None:
            return False
        self._future(task)
        return True

    def get(self, task, fresh=False):
        key = self._key(task)
        if key is None:
            return self.reader(task)
        with self.lock:
            if not fresh and key in self.values:
                return dict(self.values[key])
        if not fresh:
            future = self._future(task)
            if future:
                return dict(future.result())
            with self.lock:
                if key in self.values:
                    return dict(self.values[key])
        # Foreground miss or adoption: query directly; newer checks supersede prewarm.
        with self.lock:
            ticket = object()
            self.tickets[key] = ticket
        return self._read(task, key, ticket)

    def clear(self):
        with self.lock:
            self.tickets.clear()
            for future in self.pending.values():
                future.cancel()
            self.pending.clear()
            self.values.clear()
            self._save()

    def close(self):
        with self.lock:
            self.closed = True
            self.tickets.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)
