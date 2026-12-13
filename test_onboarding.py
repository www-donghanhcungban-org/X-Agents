import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import onboarding as o


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_matching_keys_and_untrusted_preview(self):
        key, public, fp = o.signing_key(self.root)
        self.assertEqual(o.signing_key(self.root)[2], fp)
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('PRIVATE', public.read_text())
        cfg = self.root / 'config'
        preview = ('[DEFAULT]\nuser=ocid1.user.oc1..x\ntenancy=ocid1.tenancy.oc1..t\n'
                   'region=region-1\nkey_file=/unexpected\nfingerprint=' + fp)
        with self.assertRaises(ValueError):
            o.install_profile(cfg, preview, key, 'invalid')
        self.assertFalse(cfg.exists())
        o.install_profile(cfg, preview, key, fp)
        self.assertNotIn('/unexpected', cfg.read_text())
        with self.assertRaises(FileExistsError):
            o.install_profile(cfg, preview, key, fp)
        self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)

    def test_ssh_mismatch(self):
        pub = o.ssh_key(self.root)
        pub.write_text('ssh-ed25519 wrong')
        with self.assertRaises(ValueError):
            o.ssh_key(self.root)

    def test_launch_requires_review(self):
        cfg = self.root / 'config'
        cfg.touch()
        o.ssh_key(self.root)
        with patch('onboarding.ssh_key', return_value=self.root/'vps_ed25519.pub'), patch(
                'onboarding.subprocess.run') as run, patch('builtins.input', return_value=''):
            o.setup(self.root, self.root, cfg)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-1], '--prepare-existing')
            self.assertFalse(json.loads((self.root/'config.json').read_text())['confirmed_free_tier'])
        (self.root/'state.json').touch()
        with self.assertRaises(ValueError):
            o.setup(self.root, self.root, cfg)
