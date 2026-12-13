"""Continuous, read-only host-capacity sampling per region / availability domain.

Uses OCI's compute capacity report (a snapshot, creates nothing billable) for the configured A1
shape in every region the tenancy is subscribed to, appends samples to capacity.jsonl and
computes availability statistics. It cannot see regions the tenancy is not subscribed to and it
does not measure signup approval; see LIMITATIONS.
"""
import argparse, collections, datetime, fcntl, json, pathlib, random, time
import modes

SHAPE = 'VM.Standard.A1.Flex'
AVAILABLE, FULL = 'AVAILABLE', 'OUT_OF_HOST_CAPACITY'
MIN_INTERVAL = 300
RETENTION_DAYS = 30
LIMITATIONS = [
    'Chỉ đo được các vùng mà tenancy đã đăng ký. Vùng gốc (home region) không đổi được sau khi tạo tài khoản và A1 miễn phí chỉ dùng ở vùng gốc.',
    'Không đo được "vùng nào dễ đăng ký" cho tài khoản chưa tồn tại; việc đó không có API công khai và công cụ không tạo tài khoản để dò.',
    'Đây là ảnh chụp dung lượng máy chủ tại thời điểm lấy mẫu, không bảo đảm khởi chạy sẽ thành công, và không phản ánh hạn mức miễn phí còn lại (xem allowance.py).',
    'Cần quyền tạo capacity report (ví dụ chính sách manage compute-capacity-reports ở cấp tenancy; ví dụ lấy từ tài liệu Oracle về PostgreSQL, hãy xác nhận trong IAM).',
]


def _parse(ts):
    return datetime.datetime.fromisoformat(ts)


def probe(profile, c, sdk=None, now=None):
    """One sampling pass over all subscribed regions and ADs. Returns a list of sample dicts."""
    if sdk is None:
        import oci as sdk
    now = (now or modes.now()).isoformat()
    cfg = sdk.config.from_file(profile_name=profile)
    tenancy = cfg['tenancy']  # capacity reports are created against the root compartment
    regions = sdk.identity.IdentityClient(cfg).list_region_subscriptions(tenancy).data
    out = []
    for r in regions:
        if getattr(r, 'status', 'READY') != 'READY': continue
        rcfg = dict(cfg, region=r.region_name)
        base = {'ts': now, 'region': r.region_name, 'home': bool(r.is_home_region)}
        try:
            ads = [a.name for a in sdk.identity.IdentityClient(rcfg).list_availability_domains(tenancy).data]
            compute = sdk.core.ComputeClient(rcfg, retry_strategy=sdk.retry.NoneRetryStrategy())
        except sdk.exceptions.ServiceError as e:
            out.append({**base, 'ad': '*', 'status': 'ERROR', 'error': '%s %s' % (e.status, getattr(e, 'code', ''))}); continue
        for ad in ads:
            m = sdk.core.models
            details = m.CreateComputeCapacityReportDetails(
                compartment_id=tenancy, availability_domain=ad,
                shape_availabilities=[m.CreateCapacityReportShapeAvailabilityDetails(
                    instance_shape=SHAPE, instance_shape_config=m.CapacityReportInstanceShapeConfig(ocpus=c['ocpus'], memory_in_gbs=c['memory_gb']))])
            try:
                avail = compute.create_compute_capacity_report(details).data.shape_availabilities
                a = avail[0] if avail else None
                out.append({**base, 'ad': ad, 'status': a.availability_status if a else 'ERROR',
                            'available_count': (a.available_count or 0) if a else 0})
            except sdk.exceptions.ServiceError as e:
                out.append({**base, 'ad': ad, 'status': 'ERROR', 'error': '%s %s' % (e.status, getattr(e, 'code', ''))})
    return out


def load(path):
    p = pathlib.Path(path)
    if not p.exists(): return []
    rows = []
    for line in p.read_text().splitlines():
        try: rows.append(json.loads(line))
        except ValueError: continue  # tolerate a torn last line
    return rows


def record(path, samples, now=None):
    """Append samples; drop rows older than RETENTION_DAYS (rewrite only when something expires)."""
    p = pathlib.Path(path)
    with p.open('a') as f:
        for s in samples: f.write(json.dumps(s) + '\n')
    cutoff = (now or modes.now()) - datetime.timedelta(days=RETENTION_DAYS)
    rows = load(p)
    kept = [r for r in rows if _parse(r['ts']) >= cutoff]
    if len(kept) != len(rows):
        tmp = p.with_suffix('.tmp'); tmp.write_text(''.join(json.dumps(r) + '\n' for r in kept)); tmp.replace(p)


def stats(samples, now=None, window_days=7, min_samples=12):
    """Pure: availability statistics per (region, AD) over the window."""
    now = now or modes.now(); cutoff = now - datetime.timedelta(days=window_days)
    g = {}; errors = collections.Counter()
    for s in samples:
        try: t = _parse(s['ts'])
        except (KeyError, ValueError): continue
        if t < cutoff: continue
        if s['status'] not in (AVAILABLE, FULL):
            if s['status'] == 'ERROR': errors['%s @ %s: %s' % (s['region'], s['ad'], s.get('error', '?'))] += 1
            continue  # HARDWARE_NOT_SUPPORTED etc. are not capacity signals
        d = g.setdefault((s['region'], s['ad']), {'region': s['region'], 'ad': s['ad'], 'home': bool(s.get('home')), 'n': 0, 'avail': 0,
                                                 'count_sum': 0, 'last_ts': None, 'last_status': None, 'last_available_at': None,
                                                 'hours': collections.defaultdict(lambda: [0, 0])})
        ok = s['status'] == AVAILABLE
        d['n'] += 1; d['avail'] += ok; d['count_sum'] += s.get('available_count', 0) if ok else 0
        if d['last_ts'] is None or t >= d['last_ts']: d['last_ts'], d['last_status'] = t, s['status']
        if ok and (d['last_available_at'] is None or t > d['last_available_at']): d['last_available_at'] = t
        h = d['hours'][t.astimezone(datetime.timezone.utc).hour]; h[0] += ok; h[1] += 1
    groups = []
    for d in g.values():
        hrs = sorted(((h, a / n) for h, (a, n) in d['hours'].items() if n >= 3 and a), key=lambda x: (-x[1], x[0]))[:3]
        groups.append({'region': d['region'], 'ad': d['ad'], 'home': d['home'], 'free_allowance_applies': d['home'],
                       'samples': d['n'], 'ranked': d['n'] >= min_samples,
                       'availability_ratio': round(d['avail'] / d['n'], 3),
                       'avg_available_count': round(d['count_sum'] / d['avail'], 1) if d['avail'] else 0,
                       'last_status': d['last_status'],
                       'last_available_at': d['last_available_at'].isoformat() if d['last_available_at'] else None,
                       'best_hours_utc': [h for h, _ in hrs]})
    groups.sort(key=lambda x: (not x['ranked'], -x['availability_ratio'], -x['avg_available_count'], -x['samples']))
    ranked = [x for x in groups if x['ranked']]
    pick = lambda xs: next(iter(xs), None)
    return {'window_days': window_days, 'min_samples': min_samples, 'groups': groups,
            'best_overall': pick(ranked), 'best_for_free_allowance': pick([x for x in ranked if x['free_allowance_applies']]),
            'errors': [{'what': k, 'count': v} for k, v in errors.most_common(5)], 'limitations': LIMITATIONS}


def cycle(data_dir, c, sdk=None, now=None):
    samples = probe(c.get('profile', 'DEFAULT'), c, sdk=sdk, now=now)
    record(pathlib.Path(data_dir) / 'capacity.jsonl', samples, now=now)
    return samples


def load_stats(data_dir, **kw):
    return stats(load(pathlib.Path(data_dir) / 'capacity.jsonl'), **kw)


def watch(config, data_dir, interval, sleep=time.sleep, max_cycles=None):
    if interval < MIN_INTERVAL: raise ValueError('Interval must be at least %d seconds' % MIN_INTERVAL)
    lock = open(pathlib.Path(data_dir) / 'capacity.lock', 'a')
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close(); raise SystemExit('Another capacity watcher is already running in this directory')
    try:
        n = 0; backoff = 0
        while max_cycles is None or n < max_cycles:
            n += 1
            try:
                c = json.loads(pathlib.Path(config).read_text())
                s = cycle(data_dir, c)
                print('%s sampled %d AD(s); available: %d' % (modes.now().isoformat(), len(s), sum(x['status'] == AVAILABLE for x in s)), flush=True)
                backoff = 0
            except Exception as e:  # keep watching; never crash the loop on a transient API error
                backoff = min(backoff * 2 or interval, 3600); print('Capacity sample failed:', type(e).__name__, flush=True)
            if max_cycles is None or n < max_cycles: sleep(max(interval, backoff) * random.uniform(0.9, 1.1))
    finally:
        lock.close()


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('action', choices=('once', 'watch', 'stats')); a.add_argument('--config', default='config.json')
    a.add_argument('--data', default='.'); a.add_argument('--interval', type=int, default=900)
    a.add_argument('--window-days', type=int, default=7)
    r = a.parse_args()
    try:
        if r.action == 'stats': print(json.dumps(load_stats(r.data, window_days=r.window_days), indent=2, ensure_ascii=False))
        elif r.action == 'once':
            cycle(r.data, json.loads(pathlib.Path(r.config).read_text()))
            print(json.dumps(load_stats(r.data, window_days=r.window_days), indent=2, ensure_ascii=False))
        else: watch(r.config, r.data, r.interval)
    except (ValueError, OSError) as e:
        raise SystemExit(str(e))
