import datetime as dt, json, pathlib, tempfile, types, unittest
import capacity

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
C = dict(ocpus=2, memory_gb=12)

def S(region, ad, status, hours_ago=1, count=2, home=True, **kw):
    ts = (NOW - dt.timedelta(hours=hours_ago)).isoformat()
    d = {'ts': ts, 'region': region, 'home': home, 'ad': ad, 'status': status}
    if status == 'AVAILABLE': d['available_count'] = count
    d.update(kw); return d

class StatsTests(unittest.TestCase):
    def test_ranking_and_best_for_free_allowance(self):
        rows = [S('r-home', 'AD-1', 'AVAILABLE' if i % 4 == 0 else 'OUT_OF_HOST_CAPACITY', hours_ago=i + 1) for i in range(12)]   # 25%
        rows += [S('r-other', 'AD-1', 'AVAILABLE', hours_ago=i + 1, count=5, home=False) for i in range(12)]                    # 100%
        st = capacity.stats(rows, now=NOW)
        self.assertEqual((st['best_overall']['region'], st['best_overall']['availability_ratio']), ('r-other', 1.0))
        self.assertEqual(st['best_for_free_allowance']['region'], 'r-home')   # non-home regions never get the free allowance
        self.assertEqual(st['groups'][0]['avg_available_count'], 5)

    def test_not_ranked_below_min_samples(self):
        st = capacity.stats([S('r', 'AD-1', 'AVAILABLE', hours_ago=i + 1) for i in range(5)], now=NOW)
        self.assertFalse(st['groups'][0]['ranked']); self.assertIsNone(st['best_overall'])

    def test_window_and_non_signals_excluded(self):
        rows = [S('r', 'AD-1', 'AVAILABLE', hours_ago=24 * 10),             # outside 7d window
                S('r', 'AD-2', 'HARDWARE_NOT_SUPPORTED'),
                S('r', 'AD-3', 'ERROR', error='404 NotAuthorizedOrNotFound'), S('r', 'AD-3', 'ERROR', error='404 NotAuthorizedOrNotFound')]
        st = capacity.stats(rows, now=NOW)
        self.assertEqual(st['groups'], []); self.assertEqual(st['errors'][0]['count'], 2)

    def test_best_hours_and_last_available(self):
        rows = [S('r', 'AD-1', 'AVAILABLE', hours_ago=h) for h in (24, 48, 72)] + [S('r', 'AD-1', 'OUT_OF_HOST_CAPACITY', hours_ago=h) for h in (1, 25, 49)]
        g = capacity.stats(rows, now=NOW, min_samples=1)['groups'][0]
        self.assertEqual(g['best_hours_utc'], [12]); self.assertEqual(g['last_status'], 'OUT_OF_HOST_CAPACITY')
        self.assertTrue(g['last_available_at'].startswith('2026-12-13T12'))

    def test_limitations_always_present(self):
        self.assertTrue(any('đăng ký' in x for x in capacity.stats([], now=NOW)['limitations']))

class FakeServiceError(Exception):
    def __init__(self, status, code=''): self.status, self.code = status, code

def fake_sdk(regions, ads, answers):
    """answers: {(region, ad): status | Exception}"""
    class Identity:
        def __init__(self, cfg): self.cfg = cfg
        def list_region_subscriptions(self, t): return types.SimpleNamespace(data=regions)
        def list_availability_domains(self, t): return types.SimpleNamespace(data=[types.SimpleNamespace(name=a) for a in ads[self.cfg['region']]])
    class Compute:
        def __init__(self, cfg, **kw): self.cfg = cfg
        def create_compute_capacity_report(self, d):
            a = answers[(self.cfg['region'], d.kw['availability_domain'])]
            if isinstance(a, Exception): raise a
            return types.SimpleNamespace(data=types.SimpleNamespace(shape_availabilities=[types.SimpleNamespace(availability_status=a, available_count=3 if a == 'AVAILABLE' else 0)]))
    mk = lambda **kw: types.SimpleNamespace(kw=kw, **kw)
    return types.SimpleNamespace(
        config=types.SimpleNamespace(from_file=lambda profile_name: {'tenancy': 'ocid-t', 'region': 'r-home'}),
        identity=types.SimpleNamespace(IdentityClient=Identity),
        core=types.SimpleNamespace(ComputeClient=Compute, models=types.SimpleNamespace(
            CreateComputeCapacityReportDetails=mk, CreateCapacityReportShapeAvailabilityDetails=mk, CapacityReportInstanceShapeConfig=mk)),
        retry=types.SimpleNamespace(NoneRetryStrategy=lambda: None), exceptions=types.SimpleNamespace(ServiceError=FakeServiceError))

class ProbeTests(unittest.TestCase):
    regions = [types.SimpleNamespace(region_name='r-home', is_home_region=True, status='READY'),
               types.SimpleNamespace(region_name='r-two', is_home_region=False, status='READY'),
               types.SimpleNamespace(region_name='r-pending', is_home_region=False, status='IN_PROGRESS')]
    ads = {'r-home': ['AD-1'], 'r-two': ['AD-1', 'AD-2']}

    def test_probe_covers_ready_regions_and_ads(self):
        sdk = fake_sdk(self.regions, self.ads, {('r-home', 'AD-1'): 'AVAILABLE', ('r-two', 'AD-1'): 'OUT_OF_HOST_CAPACITY', ('r-two', 'AD-2'): FakeServiceError(404, 'NotAuthorizedOrNotFound')})
        rows = capacity.probe('DEFAULT', C, sdk=sdk, now=NOW)
        got = {(r['region'], r['ad']): (r['status'], r['home']) for r in rows}
        self.assertEqual(got, {('r-home', 'AD-1'): ('AVAILABLE', True), ('r-two', 'AD-1'): ('OUT_OF_HOST_CAPACITY', False), ('r-two', 'AD-2'): ('ERROR', False)})
        self.assertNotIn('r-pending', [r['region'] for r in rows])
        self.assertEqual(next(r for r in rows if r['status'] == 'AVAILABLE')['available_count'], 3)

    def test_cycle_records_and_prunes(self):
        d = tempfile.mkdtemp(); p = pathlib.Path(d) / 'capacity.jsonl'
        old = S('r-home', 'AD-1', 'AVAILABLE', hours_ago=24 * 40)
        p.write_text(json.dumps(old) + '\nnot json{\n')
        sdk = fake_sdk(self.regions[:1], self.ads, {('r-home', 'AD-1'): 'AVAILABLE'})
        capacity.cycle(d, C, sdk=sdk, now=NOW)
        rows = capacity.load(p)
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0]['ts'], NOW.isoformat())
        other = capacity.load(pathlib.Path(d) / 'capacity-4-24.jsonl')
        self.assertEqual((other[0]['ocpus'], other[0]['memory_gb']), (4, 24))
        self.assertNotEqual(rows[0]['scope'], other[0]['scope'])
        self.assertEqual(capacity.load_stats(d, shape='4-24', now=NOW)['shape'], [4, 24])
        with self.assertRaises(ValueError): capacity.load_stats(d, shape='../secret')

class WatchTests(unittest.TestCase):
    def test_interval_floor_and_single_instance(self):
        d = tempfile.mkdtemp()
        with self.assertRaises(ValueError): capacity.watch('c.json', d, 60)
        # a failing sample must not stop the loop; sleeps are injected so the test is instant
        slept = []
        capacity.watch(str(pathlib.Path(d) / 'missing.json'), d, 300, sleep=slept.append, max_cycles=3)
        self.assertEqual(len(slept), 2)
        self.assertTrue(270 <= slept[0] <= 330)        # first failure: normal interval
        self.assertGreater(slept[1], slept[0])          # repeated failures back off

    def test_second_watcher_refused(self):
        import fcntl
        d = tempfile.mkdtemp()
        with open(pathlib.Path(d) / 'capacity.lock', 'a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(SystemExit): capacity.watch('c.json', d, 300, max_cycles=1)

class RegionTests(unittest.TestCase):
    def test_regional_history_counts_rounds_and_rejects_poor_coverage(self):
        rows = []
        for i in range(15):
            for ad in ("A", "B"):
                rows.append(S("east", ad, "AVAILABLE" if i < 6 else capacity.FULL, i))
            rows.append(S("west", "C", "ERROR" if i < 4 else "AVAILABLE", i))
            rows.append(S("old", "C", "AVAILABLE", i+1))
        history = capacity.stats(rows, now=NOW)["regional_history"]
        self.assertEqual([x["region"] for x in history if x["ranked"]], ["east"])
        self.assertEqual(history[0]["positive"], 6)
        self.assertEqual(history[0]["ratio"], 0.4)
        self.assertEqual(next(x for x in history if x["region"]=="west")["unknown"], 4)

    def test_current_ranking(self):
        def row(region, ad, count, cpu, ram):
            return S(region, ad, 'AVAILABLE', 0, count, ocpu_left=cpu, ram_left=ram, **C)
        rows = [row('a','one',10,4,120), row('a','two',10,20,12),
                row('b','one',2,40,240), S('c','one','ERROR',0),
                row('c','two',55,100,600), S('d','old','AVAILABLE',1)]
        st = capacity.stats(rows, now=NOW)
        self.assertEqual([(r['region'],r['slots']) for r in st['regions']],
                         [('a',3),('b',2),('c',None)])
        self.assertEqual(st['regions'][0]['best_ad'], 'one')
        old = capacity.stats(rows, now=NOW+dt.timedelta(minutes=21))
        self.assertTrue(old['stale'])
        self.assertTrue(all(r['slots'] is None for r in old['regions']))

    def test_available_without_physical_count(self):
        rows = [S('a','ad', 'AVAILABLE', 0, None, ocpu_left=246, ram_left=1642, **C),
                S('b','ad', 'OUT_OF_HOST_CAPACITY', 0, ocpu_left=500, ram_left=4000, **C)]
        report = capacity.stats(rows, now=NOW)
        first = report['regions'][0]
        self.assertEqual(first['region'], 'a')
        self.assertEqual(first['quota_slots'], 123)
        self.assertEqual(first['available_ads'], 1)
        self.assertIsNone(first['slots'])
        self.assertIsNone(report['groups'][0]['avg_available_count'])

    def test_instance_auth_has_no_profile_dependency(self):
        from unittest.mock import Mock
        sdk = fake_sdk(ProbeTests.regions[:1], ProbeTests.ads, {('r-home','AD-1'):'AVAILABLE'})
        sdk.auth = Mock()
        signer = sdk.auth.signers.InstancePrincipalsSecurityTokenSigner.return_value
        signer.tenancy_id, signer.region = 'tenant', 'r-home'
        sdk.config.from_file = Mock(side_effect=AssertionError())
        identity = sdk.identity.IdentityClient
        sdk.identity.IdentityClient = Mock(side_effect=lambda cfg, signer: identity(cfg))
        sdk.limits = Mock()
        sdk.limits.LimitsClient.return_value.get_resource_availability.return_value.data.available = 24
        data = capacity.probe('DEFAULT', dict(C, capacity_auth='instance_principal'), sdk=sdk)
        self.assertEqual(data[0]['ocpu_left'], 24)
        self.assertIs(sdk.limits.LimitsClient.call_args.kwargs['signer'], signer)
        sdk.config.from_file.assert_not_called()

    def test_limits_and_scope(self):
        from unittest.mock import Mock
        sdk = fake_sdk(ProbeTests.regions[:1], ProbeTests.ads, {('r-home','AD-1'):'AVAILABLE'})
        sdk.limits = Mock()
        get = sdk.limits.LimitsClient.return_value.get_resource_availability
        get.return_value.data.available = 12
        rows = capacity.probe('DEFAULT', dict(C, compartment_id='target'), sdk=sdk, now=NOW)
        self.assertEqual([x.kwargs['limit_name'] for x in get.call_args_list],
                         ['standard-a1-core-count','standard-a1-memory-count'])
        self.assertEqual(get.call_args.kwargs['compartment_id'],'target')
        st = capacity.stats([S('old','x','AVAILABLE')] + rows, now=NOW)
        self.assertEqual(len(st['groups']),1)
        self.assertEqual(st['regions'][0]['slots'],1)
        get.side_effect = PermissionError()
        rows = capacity.probe('DEFAULT', C, sdk=sdk, now=NOW)
        self.assertIsNone(capacity.stats(rows, now=NOW)['regions'][0]['slots'])

if __name__ == '__main__': unittest.main()
