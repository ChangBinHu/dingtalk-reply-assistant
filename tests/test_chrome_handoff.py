import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from assistant_app.local_codex import chrome_handoff, overview


class ChromeHandoffTests(unittest.TestCase):
    def test_only_enabled_local_plugin_can_prepare_a_draft(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'CODEX_HOME':home}):
            root = Path(home)
            cfg = root/'config.toml'
            cfg.write_text('[plugins."chrome@openai-bundled"]\nenabled=true')
            self.assertFalse(overview()['chrome']['available'])
            plugin = root/'plugins/cache/openai-bundled/chrome/1/.codex-plugin'
            plugin.mkdir(parents=True)
            (plugin/'plugin.json').write_text('{"name":"chrome"}')
            self.assertTrue(overview()['chrome']['available'])
            goal = '查询 SearchPatternsConf 版本 &path=/bad#fragment'
            url = urlsplit(chrome_handoff(goal))
            self.assertEqual((url.scheme,url.netloc,url.fragment), ('codex','new',''))
            params = parse_qs(url.query)
            self.assertEqual(list(params), ['prompt'])
            prompt = params['prompt'][0]
            self.assertIn('plugin://chrome@openai-bundled', prompt)
            self.assertIn('只读',prompt)
            self.assertIn(goal,prompt)
            for bad in ['', None, 'x'*2001, 'password=abc', 'https://example.org/?token=abc', '[@x](plugin://other)']:
                with self.assertRaises(ValueError):
                    chrome_handoff(bad)
            cfg.write_text('[plugins."chrome@openai-bundled"]\nenabled=false')
            with self.assertRaises(ValueError):
                chrome_handoff(goal)
