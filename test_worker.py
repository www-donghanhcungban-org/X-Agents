import datetime, unittest
from worker import validate, verification_age
class TestGuard(unittest.TestCase):
    def test_guard(self):
        c=dict(ocpus=2,memory_gb=12,boot_gb=200,verified_free_ocpu_hours=1500,verified_free_ram_hours=9000,verified_free_storage_gb=200,retry_seconds=300,max_attempts=20)
        validate(c)
        c['ocpus']=4
        with self.assertRaises(ValueError): validate(c)
    def test_unverified(self):
        c=dict(ocpus=2,memory_gb=12,boot_gb=200,verified_free_ocpu_hours=0,verified_free_ram_hours=0,verified_free_storage_gb=0,retry_seconds=300,max_attempts=20)
        with self.assertRaises(ValueError): validate(c)
    def test_nan(self):
        c=dict(ocpus=float('nan'),memory_gb=12,boot_gb=200,verified_free_ocpu_hours=1500,verified_free_ram_hours=9000,verified_free_storage_gb=200,retry_seconds=300,max_attempts=20)
        with self.assertRaises(ValueError): validate(c)

class TestVerificationAge(unittest.TestCase):
    def test_recent(self):
        t=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=1)).isoformat()
        self.assertAlmostEqual(verification_age({'verified_at_utc':t}),3600,delta=5)
    def test_missing_naive_and_garbage_fail_closed(self):
        for v in ('', None, '2026-01-01T00:00:00', 'yesterday'):
            with self.assertRaises(SystemExit): verification_age({'verified_at_utc':v})
        with self.assertRaises(SystemExit): verification_age({})

class TestValidateBounds(unittest.TestCase):
    base=dict(ocpus=2,memory_gb=12,boot_gb=100,verified_free_ocpu_hours=1500,verified_free_ram_hours=9000,verified_free_storage_gb=200,retry_seconds=300,max_attempts=20)
    def bad(self,**kw):
        with self.assertRaises(ValueError): validate({**self.base,**kw})
    def test_bounds(self):
        validate(self.base)
        self.bad(boot_gb=49); self.bad(boot_gb=201); self.bad(retry_seconds=299); self.bad(max_attempts=0)
        self.bad(max_attempts=101); self.bad(ocpus=0); self.bad(ocpus=True); self.bad(boot_gb=100.0)
        self.bad(memory_gb=13)  # 13*744 > 9000 allowance

if __name__=='__main__': unittest.main()


class TestWorkerGate(unittest.TestCase):
    """--apply must stop at the checklist gate before any OCI import or call."""
    def run_main(self, cfg, *argv):
        import contextlib, io, json, os, pathlib, sys, tempfile
        from unittest.mock import patch
        import worker
        d = tempfile.mkdtemp(); (pathlib.Path(d) / 'config.json').write_text(json.dumps(cfg))
        old = os.getcwd(); os.chdir(d)
        try:
            out = io.StringIO()
            with patch.object(sys, 'argv', ['worker.py', *argv]), contextlib.redirect_stdout(out), \
                 patch.dict(sys.modules, {'oci': None}):  # importing oci would raise ImportError
                try: worker.main(); return 'ok', out.getvalue()
                except SystemExit as e: return str(e), out.getvalue()
        finally: os.chdir(old)

    base = dict(mode='free_tier', ocpus=2, memory_gb=12, boot_gb=100, verified_free_ocpu_hours=1488, verified_free_ram_hours=8928,
                verified_free_storage_gb=200, retry_seconds=300, max_attempts=20, confirmed_free_tier=True)

    def test_apply_blocked_without_checklist(self):
        msg, _ = self.run_main(self.base, '--apply')
        self.assertIn('Select mode', msg)

    def test_apply_blocked_oversized_shape(self):
        msg, _ = self.run_main({**self.base, 'ocpus': 4, 'verified_free_ocpu_hours': 3000}, '--apply')
        self.assertIn('Always Free', msg)

    def test_dry_run_prints_checklist(self):
        msg, out = self.run_main(self.base)
        self.assertEqual(msg, 'ok'); self.assertIn('Mode checklist', out)


    def test_apply_requires_exact_approved_bytes_when_bound(self):
        import hashlib, json

        digest = hashlib.sha256(json.dumps(self.base).encode("utf-8")).hexdigest()
        self.assertIn("Select mode", self.run_main(self.base, "--apply", "--config-sha256", digest)[0])
        self.assertIn("Approved configuration changed",
                      self.run_main(dict(self.base, retry_seconds=600), "--apply", "--config-sha256", digest)[0])
        self.assertIn("launch mode is invalid", self.run_main(self.base, "--config-sha256", digest)[0])
