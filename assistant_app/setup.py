"""Read-only dependency checks; login is a separate explicit user action."""
import shutil
from .runtime import dws_command, codex_command


def setup_status():
    commands={'dws':dws_command(), 'codex':codex_command(), 'git':'git'}
    dependencies=[dict(name=name, installed=bool(shutil.which(command)),
                       bundled=command!=name, optional=name=='git')
                  for name,command in commands.items()]
    return dict(dependencies=dependencies,
                dependencies_ready=all(x['installed'] or x['optional'] for x in dependencies))
