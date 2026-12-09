"""Read-only dependency checks; login is a separate explicit user action."""
import shutil
from .runtime import dws_command


def setup_status():
    dependencies = [dict(name=name, installed=bool(shutil.which(dws_command() if name=='dws' else name)), bundled=name=='dws' and dws_command()!='dws')
                    for name in ('dws', 'codex', 'git')]
    return dict(dependencies=dependencies,
                dependencies_ready=all(item['installed'] for item in dependencies))
