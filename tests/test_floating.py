import importlib.util
import unittest
from pathlib import Path

spec=importlib.util.spec_from_file_location('floating',Path(__file__).resolve().parents[1]/'scripts/floating.py')
floating=importlib.util.module_from_spec(spec)
spec.loader.exec_module(floating)

class SigningTests(unittest.TestCase):
    def test_requirement_pins_certificate_and_identifier_not_build_hash(self):
        fingerprint='A1'*20
        value=floating.signing_requirement(fingerprint)
        self.assertIn('identifier "local.dingcode.floating"',value)
        self.assertIn('certificate leaf = H"'+fingerprint+'"',value)
        self.assertNotIn('cdhash',value)

    def test_invalid_or_ad_hoc_identity_is_rejected(self):
        for invalid in ('','-', 'certificate leaf = true', '0'*39):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                floating.signing_requirement(invalid)

    def test_failed_build_leaves_installed_bundle_unchanged(self):
        import tempfile
        import subprocess
        import json
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            app=root/'DingCodeFloating.app'
            binary=app/'Contents/MacOS/DingCodeFloating'
            binary.parent.mkdir(parents=True)
            binary.write_text('previous verified application')
            signing=root/'signing.json'
            signing.write_text(json.dumps({'fingerprint':'A1'*20,'keychain':'test-keychain'}))
            with patch.object(floating,'APP',app), patch.object(floating,'BINARY',binary), patch.object(floating,'SIGNING',signing), patch.object(floating.subprocess,'run',side_effect=subprocess.CalledProcessError(1,['swiftc'])):
                with self.assertRaises(subprocess.CalledProcessError):
                    floating.build()
            self.assertEqual(binary.read_text(),'previous verified application')

    def test_interrupted_replacement_restores_previous_bundle(self):
        import tempfile
        import json
        from unittest.mock import patch
        for failure in (KeyboardInterrupt(), OSError('rename failed')):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);app=root/'DingCodeFloating.app'
                binary=app/'Contents/MacOS/DingCodeFloating'
                binary.parent.mkdir(parents=True);binary.write_text('previous')
                signing=root/'signing.json'
                signing.write_text(json.dumps({'fingerprint':'A1'*20,'keychain':'test'}))
                original=Path.rename
                def rename(path, destination):
                    if path.name == app.name and path != app:
                        raise failure
                    return original(path,destination)
                with patch.object(floating,'APP',app), patch.object(floating,'BINARY',binary), patch.object(floating,'SIGNING',signing), patch.object(floating.subprocess,'run'), patch.object(Path,'rename',rename):
                    with self.assertRaises(type(failure)):
                        floating.build()
                self.assertEqual(binary.read_text(),'previous')
                self.assertFalse(app.with_name(app.name+'.previous').exists())
