"""Continuous, read-only host-capacity sampling per region / availability domain.

Uses OCI's compute capacity report (a snapshot, creates nothing billable) for the configured A1
shape in every region the tenancy is subscribed to, appends samples to capacity.jsonl and
computes availability statistics. It cannot see regions the tenancy is not subscribed to and it
does not measure signup approval; see LIMITATIONS.
"""
import hashlib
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


def remaining(sdk, cfg, compartment, ad, auth):
    """AD-scoped A1 service limits, independent of hardware and free billing."""
    try:
        client = sdk.limits.LimitsClient(cfg, retry_strategy=sdk.retry.NoneRetryStrategy(), **auth)
        def read(name):
            value = client.get_resource_availability(
                service_name='compute', limit_name='standard-a1-' + name + '-count',
                compartment_id=compartment, availability_domain=ad).data.available
            if type(value) is not int or value < 0:
                raise ValueError("Missing availability")
            return value
        return {'ocpu_left': read('core'), 'ram_left': read('memory')}
    except Exception as error:
        return {'quota_error': type(error).__name__}


def probe(profile, c, sdk=None, now=None):
    """One sampling pass over all subscribed regions and ADs. Returns a list of sample dicts."""
    if sdk is None:
        import oci as sdk
    if any(type(c[k]) not in (int, float) or not 0 < c[k] <= 1024 for k in ('ocpus', 'memory_gb')):
        raise ValueError('Invalid A1 sampling shape')
    now = (now or modes.now()).isoformat()
    auth = {}
    if c.get('capacity_auth') == 'instance_principal':
        signer = sdk.auth.signers.InstancePrincipalsSecurityTokenSigner()
        cfg = {'tenancy': signer.tenancy_id, 'region': signer.region}
        auth = {'signer': signer}
    elif c.get('capacity_auth', 'profile') == 'profile':
        cfg = sdk.config.from_file(profile_name=profile)
    else:
        raise ValueError('Unknown capacity_auth')
    tenancy = cfg['tenancy']  # capacity reports are created against the root compartment
    compartment = c.get('compartment_id')
    if not compartment or compartment == 'REPLACE':
        compartment = tenancy
    scope = hashlib.sha256(json.dumps([tenancy, compartment, SHAPE, c['ocpus'], c['memory_gb']]).encode()).hexdigest()
    regions = sdk.identity.IdentityClient(cfg, **auth).list_region_subscriptions(tenancy).data
    out = []
    for r in regions:
        if getattr(r, 'status', 'READY') != 'READY': continue
        rcfg = dict(cfg, region=r.region_name)
        base = {'ts': now, 'scope': scope, 'ocpus': c['ocpus'], 'memory_gb': c['memory_gb'], 'region': r.region_name, 'home': bool(r.is_home_region)}
        try:
            ads = [a.name for a in sdk.identity.IdentityClient(rcfg, **auth).list_availability_domains(tenancy).data]
            compute = sdk.core.ComputeClient(rcfg, retry_strategy=sdk.retry.NoneRetryStrategy(), **auth)
        except sdk.exceptions.ServiceError as e:
            out.append({**base, 'ad': '*', 'status': 'ERROR', 'error': '%s %s' % (e.status, getattr(e, 'code', ''))}); continue
        except Exception as e:
            out.append({**base, 'ad': '*', 'status': 'ERROR', 'error': type(e).__name__})
            continue
        if not ads:
            out.append({**base, 'ad': '*', 'status': 'ERROR', 'error': 'No domains'})
        for ad in ads:
            row = {**base, 'ad': ad, **remaining(sdk, rcfg, compartment, ad, auth)}
            m = sdk.core.models
            details = m.CreateComputeCapacityReportDetails(
                compartment_id=tenancy, availability_domain=ad,
                shape_availabilities=[m.CreateCapacityReportShapeAvailabilityDetails(
                    instance_shape=SHAPE, instance_shape_config=m.CapacityReportInstanceShapeConfig(ocpus=c['ocpus'], memory_in_gbs=c['memory_gb']))])
            try:
                avail = compute.create_compute_capacity_report(details).data.shape_availabilities
                a = avail[0] if avail else None
                out.append({**row, 'status': a.availability_status if a else 'ERROR',
                            'available_count': a.available_count if a else None})
            except sdk.exceptions.ServiceError as e:
                out.append({**row, 'status': 'ERROR', 'error': '%s %s' % (e.status, getattr(e, 'code', ''))})
            except Exception as e:
                out.append({**row, 'status': 'ERROR', 'error': type(e).__name__})
    return out


def load(path):
    p = pathlib.Path(path)
    if not p.exists(): return []
    rows = []
    for line in p.read_text().splitlines():
        try:
            row = json.loads(line)
            if (isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ('ts','region','ad','status'))
                    and _parse(row['ts']).utcoffset() is not None):
                rows.append(row)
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


def region_snapshot(samples, now):
    """Use a single pass. Never carry a positive reading through an API failure."""
    if not samples:
        return {'regions': [], 'stale': True, 'sampled_at': None}
    stamp = max(_parse(s['ts']) for s in samples)
    stale = (now - stamp).total_seconds() > 1200
    regions = {}
    for s in samples:
        if _parse(s['ts']) != stamp:
            continue
        r = regions.setdefault(s['region'], dict(region=s['region'], home=s['home'],
            domains=0, measured=0, quota_slots=0, available_ads=0, slots=0, best_ad=None, best_slots=0, details=[]))
        r['domains'] += 1
        count = 0 if s['status'] == FULL else s.get('available_count')
        slots = None
        if (s['status'] in (AVAILABLE, FULL) and 'ocpu_left' in s and 'ram_left' in s):
            quota = int(min(s['ocpu_left'] // s['ocpus'], s['ram_left'] // s['memory_gb']))
            r['measured'] += 1
            r['quota_slots'] += quota
            r['available_ads'] += int(s['status'] == AVAILABLE and quota > 0)
            if type(count) is int and count >= 0:
                slots = min(count, quota)
                if r['slots'] is not None:
                    r['slots'] += slots
                if slots > r['best_slots']:
                    r.update(best_ad=s['ad'], best_slots=slots)
            else:
                r['slots'] = None
        r['details'].append(dict(ad=s['ad'], status=s['status'], hosts=count,
            ocpus=s.get('ocpu_left'), ram_gb=s.get('ram_left'), slots=slots,
            quota_error=s.get('quota_error')))
    rows = list(regions.values())
    for r in rows:
        r['complete'] = r['measured'] == r['domains']
        if stale or not r['complete']:
            r.update(slots=None, quota_slots=None, available_ads=None)
        if r['slots'] is None:
            r.update(best_ad=None, best_slots=None)
    rows.sort(key=lambda r: (r['quota_slots'] is None, not r['available_ads'],
                             r['slots'] is None, -(r['slots'] or 0), -(r['quota_slots'] or 0), r['region']))
    return dict(regions=rows, sampled_at=stamp.isoformat(), stale=stale,
                shape=[samples[-1].get('ocpus'), samples[-1].get('memory_gb')])


def rank_regions(samples, now, min_samples):
    """Count each regional observation once regardless of the number of ADs."""
    rounds = collections.defaultdict(dict)
    for row in samples:
        rounds[row['region'], _parse(row['ts'])][row['ad']] = row
    regions = {}
    for (region, stamp), domains in sorted(rounds.items()):
        item = regions.setdefault(region, dict(region=region, home=bool(next(iter(domains.values())).get('home')),
                                                positive=0, measured=0, unknown=0, last_available=None))
        values = list(domains.values())
        available = any(x['status'] == AVAILABLE and
                        (x.get('available_count') is None or x['available_count'] > 0)
                        for x in values)
        if available:
            item['positive'] += 1
            item['last_available'] = stamp.isoformat()
        if available or all(x['status'] == FULL for x in values):
            item['measured'] += 1
        else:
            item['unknown'] += 1
        item['current'] = available
        item['stale'] = (now - stamp).total_seconds() > 1200
    for r in regions.values():
        total = r['measured'] + r['unknown']
        r['ranked'] = (not r['stale'] and r['positive'] > 0 and r['measured'] >= min_samples
                       and r['measured'] >= 0.8 * total)
        r['ratio'] = round(r['positive'] / total, 4)
    return sorted(regions.values(), key=lambda r: (not r['ranked'], -r['ratio'],
                                                   -r['measured'], r['region']))


def stats(samples, now=None, window_days=7, min_samples=12):
    """Pure: availability statistics per (region, AD) over the window."""
    now = now or modes.now(); cutoff = now - datetime.timedelta(days=window_days)
    valid = []
    for row in samples:
        try:
            if cutoff <= _parse(row['ts']) <= now:
                valid.append(row)
        except (KeyError, ValueError, TypeError):
            continue
    samples = valid
    if samples:
        scope = max(samples, key=lambda s: _parse(s['ts'])).get('scope')
        samples = [s for s in samples if s.get('scope') == scope]
    g = {}; errors = collections.Counter()
    for s in samples:
        t = _parse(s['ts'])
        if s['status'] not in (AVAILABLE, FULL):
            if s['status'] == 'ERROR': errors['%s @ %s: %s' % (s['region'], s['ad'], s.get('error', '?'))] += 1
            continue  # HARDWARE_NOT_SUPPORTED etc. are not capacity signals
        d = g.setdefault((s['region'], s['ad']), {'region': s['region'], 'ad': s['ad'], 'home': bool(s.get('home')), 'n': 0, 'avail': 0,
                                                 'count_sum': 0, 'known': 0, 'last_ts': None, 'last_status': None, 'last_available_at': None,
                                                 'hours': collections.defaultdict(lambda: [0, 0])})
        ok = s['status'] == AVAILABLE
        d['n'] += 1; d['avail'] += ok; d['count_sum'] += (s.get('available_count') or 0) if ok else 0
        if ok and s.get('available_count') is not None:
            d['known'] += 1
        if d['last_ts'] is None or t >= d['last_ts']: d['last_ts'], d['last_status'] = t, s['status']
        if ok and (d['last_available_at'] is None or t > d['last_available_at']): d['last_available_at'] = t
        h = d['hours'][t.astimezone(datetime.timezone.utc).hour]; h[0] += ok; h[1] += 1
    groups = []
    for d in g.values():
        hrs = sorted(((h, a / n) for h, (a, n) in d['hours'].items() if n >= 3 and a), key=lambda x: (-x[1], x[0]))[:3]
        groups.append({'region': d['region'], 'ad': d['ad'], 'home': d['home'], 'free_allowance_applies': d['home'],
                       'samples': d['n'], 'ranked': d['n'] >= min_samples,
                       'availability_ratio': round(d['avail'] / d['n'], 3),
                       'avg_available_count': round(d['count_sum'] / d['known'], 1) if d['known'] else None,
                       'last_status': d['last_status'],
                       'last_available_at': d['last_available_at'].isoformat() if d['last_available_at'] else None,
                       'best_hours_utc': [h for h, _ in hrs]})
    groups.sort(key=lambda x: (not x['ranked'], -x['availability_ratio'], -(x['avg_available_count'] or 0), -x['samples']))
    ranked = [x for x in groups if x['ranked']]
    pick = lambda xs: next(iter(xs), None)
    return {**region_snapshot(samples, now), 'regional_history': rank_regions(samples, now, min_samples),
            'window_days': window_days, 'min_samples': min_samples, 'groups': groups,
            'best_overall': pick(ranked), 'best_for_free_allowance': pick([x for x in ranked if x['free_allowance_applies']]),
            'errors': [{'what': k, 'count': v} for k, v in errors.most_common(5)], 'limitations': LIMITATIONS}


def cycle(data_dir, c, sdk=None, now=None):
    samples = []
    for cpu, ram, filename in ((2, 12, 'capacity.jsonl'), (4, 24, 'capacity-4-24.jsonl')):
        rows = probe(c.get('profile', 'DEFAULT'), dict(c, ocpus=cpu, memory_gb=ram), sdk=sdk, now=now)
        record(pathlib.Path(data_dir) / filename, rows, now=now)
        samples.extend(rows)
    return samples


def load_stats(data_dir, shape='2-12', **kw):
    files = {'2-12': 'capacity.jsonl', '4-24': 'capacity-4-24.jsonl'}
    if shape not in files: raise ValueError('Unknown shape')
    return stats(load(pathlib.Path(data_dir) / files[shape]), **kw)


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
                failed = not s or all(x['status'] == 'ERROR' or 'quota_error' in x for x in s)
                backoff = min(backoff * 2 or interval, 3600) if failed else 0
            except Exception as e:  # keep watching; never crash the loop on a transient API error
                backoff = min(backoff * 2 or interval, 3600); print('Capacity sample failed:', type(e).__name__, flush=True)
            if max_cycles is None or n < max_cycles: sleep(max(interval, backoff) * random.uniform(1, 1.1))
    finally:
        lock.close()


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('action', choices=('once', 'watch', 'stats')); a.add_argument('--config', default='config.json')
    a.add_argument('--data', default='.'); a.add_argument('--interval', type=int, default=300)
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
