"""Short-lived, task-scoped CLI rollouts. Never share a writable Codex home."""
import hashlib
from pathlib import Path
import threading
import time
import uuid


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    def expire(self):
        with self.lock:
            now=time.monotonic()
            self.entries={k:v for k,v in self.entries.items() if v[0]>now}

    def restore(self, key, home):
        with self.lock:
            item = self.entries.pop(key, None)
        if not item or item[0] < time.monotonic():
            return None
        _, sid, path, data = item
        target = home / path
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open('xb') as out:
            out.write(data)
        return sid

    def save(self, key, home, sid):
        if not sid or str(uuid.UUID(sid)) != sid:
            return
        files = list((home/'sessions').rglob('rollout-*-'+sid+'.jsonl'))
        if len(files)!=1 or files[0].is_symlink() or not files[0].resolve().is_relative_to(home.resolve()):
            return
        with files[0].open('rb') as src:
            data = src.read(1024*1024+1)
        if not data or len(data)>1024*1024:
            return
        with self.lock:
            now=time.monotonic()
            self.entries={k:v for k,v in self.entries.items() if v[0]>now}
            if len(self.entries)>=16:
                self.entries.pop(next(iter(self.entries)))
            self.entries[key]=(now+900,sid,files[0].relative_to(home),data)


def isolated_home(env, root):
    """Keep auth and config out of the rollout cache."""
    source=Path(env.get('CODEX_HOME') or Path.home()/'.codex')
    home=root/'codex-home'
    if source!=home:
        home.mkdir(mode=0o700)
        auth=source/'auth.json'
        if auth.is_file():
            (home/'auth.json').symlink_to(auth.resolve())
        env['CODEX_HOME']=str(home)
    h=hashlib.sha256()
    for name in ('config.toml','auth.json','.credentials.json'):
        path=home/name
        if path.is_file():
            h.update(hashlib.sha256(path.read_bytes()).digest())
    h.update(env.get('OPENAI_API_KEY','').encode())
    return home,h.digest()
