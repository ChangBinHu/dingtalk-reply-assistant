"""Read-only first-run checks; never starts login or installs third-party tools."""
import shutil


def setup_status():
    dependencies = [dict(name=name, installed=bool(shutil.which(name)))
                    for name in ('dws', 'codex', 'git')]
    return dict(dependencies=dependencies,
                dependencies_ready=all(item['installed'] for item in dependencies))
