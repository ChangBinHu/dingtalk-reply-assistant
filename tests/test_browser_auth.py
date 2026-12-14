import unittest
from unittest.mock import patch
from assistant_app import browser_review as b


class BrowserAuthTests(unittest.TestCase):
    def test_parse(self):
        token='x'*43
        self.assertEqual(b.parse_token('PLAYWRIGHT_MCP_EXTENSION_TOKEN='+token+'\n'),token)
        for bad in ('','bad',token+'\nsecond',token+'!'):
            with self.assertRaises(b.BrowserError):
                b.parse_token(bad)

    def test_failed_connection_does_not_replace_saved_credential(self):
        with patch.object(b,'prompt_token',return_value='z'*43),patch.object(b,'review',side_effect=b.BrowserError('failed')),patch.object(b,'keychain') as key:
            with self.assertRaises(b.BrowserError):
                b.authorize()
            key.assert_not_called()

    def test_verified_then_saved_and_revoked(self):
        with patch.object(b,'prompt_token',return_value='a'*43),patch.object(b,'review') as check,patch.object(b,'keychain') as key:
            b.authorize()
            check.assert_called_once_with(credential='a'*43)
            key.assert_called_once_with('save','a'*43)
            b.disconnect()
            key.assert_called_with('remove')

    def test_only_playwright_receives_token(self):
        with patch.object(b,'keychain',return_value='t'*43),patch.object(b.Session,'rpc'),patch.object(b.subprocess,'Popen') as process:
            with b.Session(['node','cli.js'],'/tmp',lambda:False):pass
            self.assertNotIn('t'*43,str(process.call_args.args))
            self.assertEqual(process.call_args.kwargs['env']['PLAYWRIGHT_MCP_EXTENSION_TOKEN'],'t'*43)
