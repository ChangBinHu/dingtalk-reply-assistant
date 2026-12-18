import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from assistant_app import browser_auth as auth


class Bridge(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'DingCodeKeychain'
        self.path.write_bytes(b'component')
        self.digest=hashlib.sha256(self.path.read_bytes()).hexdigest()

    def invoke(self,action,value=None):
        return auth._bridge(self.path,self.digest,action,value)

    @patch.object(subprocess,'run')
    def test_private_pipe(self,run):
        token='a'*43
        run.return_value=subprocess.CompletedProcess([],0,b'')
        self.invoke('save',token)
        args=run.call_args
        self.assertEqual(args.kwargs['input'],token.encode())
        self.assertNotIn(token,str(args.args))
        self.assertEqual(args.kwargs['env'],{})
        run.return_value.stdout=token.encode()
        self.assertEqual(self.invoke('read'),token)
        run.return_value.returncode=3
        self.assertFalse(self.invoke('exists'))
        self.assertIsNone(self.invoke('read'))
        run.return_value.returncode=4
        with self.assertRaises(auth.BrowserError) as error:self.invoke('read')
        self.assertNotIn(token,str(error.exception))

    @patch.object(subprocess,'run')
    def test_no_untrusted_helper(self,run):
        self.path.write_bytes(b'changed')
        with self.assertRaises(auth.BrowserError):self.invoke('save','a'*43)
        self.path.unlink()
        with self.assertRaises(auth.BrowserError):self.invoke('read')
        run.assert_not_called()
