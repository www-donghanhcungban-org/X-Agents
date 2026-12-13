import json, pathlib, tempfile, unittest
import allowance, modes

C = dict(mode='free_tier', ocpus=2, memory_gb=12, boot_gb=100, verified_free_ocpu_hours=0, verified_free_ram_hours=0,
         verified_free_storage_gb=0, retry_seconds=300, max_attempts=20, confirmed_free_tier=False, verified_at_utc='')
NONE = {'ocpus': 0, 'memory_gb': 0, 'storage_gb': 0}

class EvaluateTests(unittest.TestCase):
    def test_empty_tenancy_passes(self):
        r = allowance.evaluate(NONE, C)
        self.assertTrue(r['ok'])
        self.assertEqual(r['config_values'], {'verified_free_ocpu_hours': 1488, 'verified_free_ram_hours': 8928, 'verified_free_storage_gb': 200})

    def test_existing_usage_blocks(self):
        r = allowance.evaluate({'ocpus': 1, 'memory_gb': 6, 'storage_gb': 150}, C)
        self.assertFalse(r['ok']); self.assertEqual(len(r['problems']), 3)

    def test_fully_used_has_zero_hours_not_negative(self):
        r = allowance.evaluate({'ocpus': 3, 'memory_gb': 20, 'storage_gb': 300}, C)
        self.assertTrue(all(v == 0 for v in r['config_values'].values()))

class RunTests(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp()); self.cfg = self.root / 'config.json'
        self.cfg.write_text(json.dumps(C))

    def prep(self):
        modes.select(self.root, 'free_tier'); modes.complete_manual(self.root, 'register'); modes.complete_manual(self.root, 'verify')

    def test_requires_earlier_steps(self):
        modes.select(self.root, 'free_tier')
        with self.assertRaises(ValueError): allowance.run(self.cfg, self.root, collector=lambda p: NONE)

    def test_success_writes_config_and_marks_step(self):
        self.prep()
        r = allowance.run(self.cfg, self.root, write_config=True, collector=lambda p: NONE)
        self.assertTrue(r['ok'])
        c = json.loads(self.cfg.read_text())
        self.assertEqual(c['verified_free_ocpu_hours'], 1488); self.assertTrue(c['verified_at_utc'])
        self.assertFalse(c['confirmed_free_tier'])  # human confirmation is never set automatically
        self.assertIn('allowance', modes.load(self.root)['done'])

    def test_failure_changes_nothing(self):
        self.prep()
        before = self.cfg.read_text()
        r = allowance.run(self.cfg, self.root, write_config=True, collector=lambda p: {'ocpus': 2, 'memory_gb': 12, 'storage_gb': 0})
        self.assertFalse(r['ok'])
        self.assertEqual(self.cfg.read_text(), before); self.assertNotIn('allowance', modes.load(self.root)['done'])

    def test_mode_mismatch(self):
        self.prep(); self.cfg.write_text(json.dumps({**C, 'mode': 'payg'}))
        with self.assertRaises(ValueError): allowance.run(self.cfg, self.root, collector=lambda p: NONE)

    def test_refresh_after_completed_check(self):
        self.prep()
        allowance.run(self.cfg, self.root, write_config=True, collector=lambda p: NONE)
        p = modes.load(self.root)
        p['done']['allowance'] = '2020-01-01T00:00:00+00:00'
        modes._save(self.root, p)
        allowance.run(self.cfg, self.root, write_config=True, collector=lambda p: NONE)
        self.assertNotEqual(modes.load(self.root)['done']['allowance'], '2020-01-01T00:00:00+00:00')

if __name__ == '__main__': unittest.main()
