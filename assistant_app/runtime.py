"""Keep DWS's self-extracted runtime outside the sealed application bundle."""
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

_prepared_dws=None


def bundled_dws():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent.parent/'tools/dws'
    return None


def prepare_dws(state_dir):
    global _prepared_dws
    source=bundled_dws()
    if source is None:return
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    directory=state_dir/'runtime'/'dws'/digest
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    directory.chmod(0o700)
    target=directory/'dws'
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest()!=digest:
        with tempfile.NamedTemporaryFile(dir=directory,delete=False) as temporary:
            staging=Path(temporary.name)
        try:
            shutil.copyfile(source,staging)
            staging.chmod(0o700)
            os.replace(staging,target)
        finally:
            staging.unlink(missing_ok=True)
    target.chmod(0o700)
    _prepared_dws=str(target)


def dws_command():
    if bundled_dws() is not None:
        if not _prepared_dws:
            raise RuntimeError('内置 DWS 尚未初始化，请重启钉小助')
        return _prepared_dws
    return 'dws'


def codex_command():
    if getattr(sys, 'frozen', False):
        return str(Path(sys.executable).parent.parent/'tools/codex')
    return 'codex'


_codex_state=None


def configure_codex(state_dir):
    global _codex_state
    _codex_state=Path(state_dir)/'codex-auth'


def codex_environment():
    env=dict(os.environ)
    if _codex_state is not None:
        try:
            name=(_codex_state/'current').read_text().strip()
            # Only accept an app-created account directory, never an arbitrary path.
            import uuid
            if str(uuid.UUID(name))==name and (_codex_state/name/'auth.json').is_file():
                env['CODEX_HOME']=str(_codex_state/name)
        except (OSError, ValueError):pass
    return env
