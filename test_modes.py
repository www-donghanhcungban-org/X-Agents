import datetime, json, pathlib, tempfile, unittest
import modes

def cfg(**kw):
    c = dict(mode='free_tier', ocpus=2, memory_gb=12, boot_gb=100, confirmed_free_tier=True, confirmed_payg_and_zero_cost=True)
    c.update(kw); return c

class ModesTests(unittest.TestCase):
    def setUp(self): self.root = tempfile.mkdtemp()

    def advance(self, *steps):
        for s in steps: modes.complete_manual(self.root, s)

    def test_requires_mode_and_order(self):
        with self.assertRaises(ValueError): modes.complete_manual(self.root, 'register')
        modes.select(self.root, 'free_tier')
        with self.assertRaises(ValueError): modes.complete_manual(self.root, 'verify')  # out of order
        self.advance('register', 'verify')
        with self.assertRaises(ValueError): modes.complete_manual(self.root, 'verify')  # twice
        with self.assertRaises(ValueError): modes.complete_manual(self.root, 'allowance')  # auto step
        with self.assertRaises(ValueError): modes.complete_manual(self.root, 'provision')

    def test_unknown_mode(self):
        with self.assertRaises(ValueError): modes.select(self.root, 'bogus')

    def test_payg_has_upgrade_step_free_does_not(self):
        modes.select(self.root, 'free_tier')
        self.assertNotIn('upgrade_payg', [s['id'] for s in modes.describe(self.root)['steps']])
        modes.select(self.root, 'payg')
        self.assertIn('upgrade_payg', [s['id'] for s in modes.describe(self.root)['steps']])

    def test_switch_keeps_only_signup_steps(self):
        modes.select(self.root, 'free_tier'); self.advance('register', 'verify'); modes.complete_auto(self.root, 'allowance')
        p = modes.select(self.root, 'payg')
        self.assertEqual(sorted(p['done']), ['register', 'verify'])
        self.assertEqual(modes.describe(self.root)['steps'][2]['current'], True)  # upgrade_payg next

    def test_gate_free_tier_happy_path(self):
        modes.select(self.root, 'free_tier')
        with self.assertRaises(ValueError): modes.gate(self.root, cfg())
        self.advance('register', 'verify'); modes.complete_auto(self.root, 'allowance')
        modes.gate(self.root, cfg())
        self.assertTrue(modes.describe(self.root)['ready'])

    def test_gate_payg_needs_upgrade(self):
        modes.select(self.root, 'payg'); self.advance('register', 'verify')
        with self.assertRaises(ValueError) as e: modes.gate(self.root, cfg(mode='payg'))
        self.assertIn('upgrade_payg', str(e.exception))
        self.advance('upgrade_payg'); modes.complete_auto(self.root, 'allowance')
        modes.gate(self.root, cfg(mode='payg'))

    def test_gate_needs_mode_confirmation_flag(self):
        modes.select(self.root, 'free_tier'); self.advance('register', 'verify'); modes.complete_auto(self.root, 'allowance')
        with self.assertRaises(ValueError): modes.gate(self.root, cfg(confirmed_free_tier=False))
        with self.assertRaises(ValueError): modes.gate(self.root, cfg(confirmed_free_tier=None))

    def test_gate_mode_mismatch_and_stale_allowance(self):
        modes.select(self.root, 'free_tier'); self.advance('register', 'verify'); modes.complete_auto(self.root, 'allowance')
        with self.assertRaises(ValueError): modes.gate(self.root, cfg(mode='payg'))
        p = modes.load(self.root)
        p['done']['allowance'] = (modes.now() - datetime.timedelta(hours=25)).isoformat()
        modes._save(self.root, p)
        with self.assertRaises(ValueError): modes.gate(self.root, cfg())

    def test_default_mode_is_payg_for_legacy_configs(self):
        c = cfg(); del c['mode']
        modes.select(self.root, 'free_tier')
        with self.assertRaises(ValueError): modes.gate(self.root, c)

    def test_shape_cap(self):
        modes.check_shape(cfg())
        for kw in (dict(ocpus=4), dict(memory_gb=24), dict(boot_gb=201)):
            with self.assertRaises(ValueError): modes.check_shape(cfg(**kw))
            with self.assertRaises(ValueError): modes.gate(self.root, cfg(**kw))

    def test_corrupt_progress_is_ignored(self):
        (pathlib.Path(self.root) / 'progress.json').write_text('{"mode":"free_tier","done":[]}')
        self.assertIsNone(modes.load(self.root)['mode'])

if __name__ == '__main__': unittest.main()
