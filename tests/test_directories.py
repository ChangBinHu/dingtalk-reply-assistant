import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app.directories import choose_directory


class DirectoryTests(unittest.TestCase):
    def test_uses_current_packaged_app_instead_of_developer_install(self):
        with patch.dict('os.environ', {'DINGCODE_APP_BINARY': '/Applications/DingCodeFloating.app/Contents/MacOS/DingCodeFloating'}):
            with patch('assistant_app.directories.subprocess.run',return_value=subprocess.CompletedProcess([],0,'{"path":null}','')) as run, patch.object(Path,'is_file',return_value=True):
                choose_directory('')
                self.assertEqual(run.call_args.args[0][0], '/Applications/DingCodeFloating.app/Contents/MacOS/DingCodeFloating')
    def test_selected_directory_and_cancel(self):
        with tempfile.TemporaryDirectory() as temp:
            for result in [{'path':temp}, {'path':None}]:
                with patch('assistant_app.directories.subprocess.run',return_value=subprocess.CompletedProcess([],0,json.dumps(result),'')), patch.object(Path,'is_file',return_value=True):
                    self.assertEqual(choose_directory('')['path'],str(Path(result['path']).resolve()) if result['path'] else None)
    def test_file_is_rejected(self):
        with tempfile.NamedTemporaryFile() as file:
            with patch('assistant_app.directories.subprocess.run',return_value=subprocess.CompletedProcess([],0,json.dumps({'path':file.name}),'')), patch.object(Path,'is_file',return_value=True):
                with self.assertRaises(ValueError):choose_directory('')
