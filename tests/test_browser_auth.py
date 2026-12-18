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

    def test_process_cache(self):
        from assistant_app import browser_auth as auth
        from concurrent.futures import ThreadPoolExecutor
        def read():
            return auth.keychain('read',service=b'test')
        with patch.object(auth,'_keychain',return_value='a'*43) as native:
            with ThreadPoolExecutor(4) as pool:
                self.assertEqual(list(pool.map(lambda _:read(),range(12))),['a'*43]*12)
            self.assertEqual(native.call_count,1)
            auth.keychain('save','b'*43,service=b'test')
            self.assertEqual(read(),'b'*43)
            native.side_effect=auth.BrowserError('denied')
            with self.assertRaises(auth.BrowserError):
                auth.keychain('save','c'*43,service=b'test')
            self.assertEqual(read(),'b'*43)
            native.side_effect=None
            auth.keychain('remove',service=b'test')
            native.return_value=None
            self.assertIsNone(read())
            native.return_value='d'*43
            self.assertEqual(read(),'d'*43)
            native.return_value=False
            self.assertFalse(auth.keychain('exists',service=b'test'))
            self.assertFalse(read())
