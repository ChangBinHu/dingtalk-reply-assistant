import importlib.util
import unittest
from pathlib import Path


class PackagingTests(unittest.TestCase):
    def module(self):
        path=Path(__file__).resolve().parents[1]/'scripts/package.py'
        self.assertTrue(path.is_file(), '独立安装包构建入口尚未实现')
        spec=importlib.util.spec_from_file_location('dingcode_package',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module

    def test_release_requires_real_identity_and_notary_profile(self):
        package=self.module()
        for identity,profile in [('', ''), ('-', 'profile'), ('DingCode Floating Local Signing', 'profile'), ('Developer ID Application: Example (TEAM)', '')]:
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                package.validate_release(True,identity,profile)
        package.validate_release(True,'Developer ID Application: Example (TEAM)','notary-profile')

    def test_version_cannot_escape_output_directory(self):
        package=self.module()
        for version in ('../escape', '1/2', '', 'v1; echo bad'):
            with self.assertRaises(ValueError): package.validate_version(version)
        self.assertEqual(package.validate_version('0.3.0-preview.1'),'0.3.0-preview.1')

    def test_packaged_resources_are_explicit_not_a_copy_of_workspace(self):
        package=self.module()
        self.assertEqual(package.WEB_FILES, ('index.html', 'app.js', 'style.css'))

    def test_stable_backend_signature(self):
        package=self.module()
        identity=dict(fingerprint='A'*40,keychain='login')
        args=package.backend_sign(['codesign','--sign','-'],identity)
        self.assertIn('local.dingcode.floating.backend',args)
        self.assertIn('A'*40,args)
        self.assertNotIn('-',args)
        self.assertIn('certificate leaf',args[-1])
        self.assertIn('Developer ID',package.backend_sign(['codesign','--sign','Developer ID'],None))

    def test_helper_reuse_requires_matching_signature(self):
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        package=self.module()
        with TemporaryDirectory() as tmp:
            src=Path(tmp)/'previous'
            dest=Path(tmp)/'next'
            src.write_bytes(b'unchanged')
            with patch.object(package.subprocess,'run') as verify:
                verify.return_value.returncode=1
                self.assertFalse(package.reuse_helper(src,dest,'trusted'))
                self.assertFalse(dest.exists())
                verify.return_value.returncode=0
                self.assertTrue(package.reuse_helper(src,dest,'trusted'))
                self.assertEqual(dest.read_bytes(),src.read_bytes())
                self.assertIn('=trusted',verify.call_args.args[0])
