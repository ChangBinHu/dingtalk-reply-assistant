import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant_app.config import Config, validate_config


class SetupTests(unittest.TestCase):
    def test_first_run_has_no_personal_project_or_active_listeners(self):
        with tempfile.TemporaryDirectory() as root:
            value = Config(Path(root)/'config.json').get()
            self.assertEqual(value['projects'], [])
            self.assertFalse(value['listen_at'])
            self.assertEqual(value['private_mode'], 'off')
            self.assertFalse(value['memory_enabled'])

    def test_empty_projects_can_be_saved_and_existing_config_preserved(self):
        self.assertEqual(validate_config({'projects': []})['projects'], [])
        with tempfile.TemporaryDirectory() as root:
            value = validate_config(dict(projects=[dict(id='mine', name='Mine', path=root,
                                                        description='', keywords=[])],
                                         private_mode='all', listen_at=True))
            path = Path(root)/'config.json'
            path.write_text(json.dumps(value))
            self.assertEqual(Config(path).get(), value)

    def test_dependency_checks_report_missing_without_running_commands(self):
        from assistant_app.setup import setup_status
        with patch('assistant_app.setup.shutil.which', return_value=None):
            status = setup_status()
        self.assertFalse(status['dependencies_ready'])
        self.assertEqual({x['name'] for x in status['dependencies']}, {'dws', 'codex', 'git'})
        self.assertTrue(all(not x['installed'] for x in status['dependencies']))

    def test_fresh_install_does_not_query_dingtalk_account(self):
        from assistant_app.service import Service
        with tempfile.TemporaryDirectory() as root:
            service=Service(Path(root))
            with patch('assistant_app.service.identity') as identity:
                service.start()
                try:
                    service.manager.join(2)
                    identity.assert_not_called()
                    self.assertEqual(service.listeners, [])
                finally:
                    service.stop()
