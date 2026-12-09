import importlib.util
import unittest
from pathlib import Path


class InstallTests(unittest.TestCase):
    def test_loading_retries_transient_launchctl_bootout_race(self):
        import subprocess
        from unittest.mock import patch
        script=Path(__file__).resolve().parents[1]/'scripts'/'manage.py'
        spec=importlib.util.spec_from_file_location('manage_retry', script)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        outcomes=[subprocess.CompletedProcess([],5,'','transient'),subprocess.CompletedProcess([],0,'','')]
        with patch.object(module,'launchctl',side_effect=outcomes) as run, patch('time.sleep'):
            module.load_agent('gui/501')
            self.assertEqual(run.call_count,2)

    def test_launch_agent_runs_current_python_in_project(self):
        script=Path(__file__).resolve().parents[1]/'scripts'/'manage.py'
        spec=importlib.util.spec_from_file_location('manage', script)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config=module.launch_agent()
        self.assertEqual(config['ProgramArguments'][1:3], ['-m','assistant_app'])
        self.assertTrue(Path(config['ProgramArguments'][0]).is_absolute())
        self.assertEqual(config['WorkingDirectory'], str(script.parents[1]))
        self.assertTrue(config['RunAtLoad'])
        self.assertNotIn('Shell', config)


if __name__ == '__main__':
    unittest.main()
