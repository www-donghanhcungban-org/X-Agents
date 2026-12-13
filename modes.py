"""Provisioning modes: an ordered, locally tracked checklist gating the worker.

Manual steps (signup, verification, PAYG upgrade) are done by the account owner on
Oracle's official site; this module only records that the owner confirmed them.
Nothing here talks to Oracle.
"""
import argparse, datetime, json, pathlib

# Oracle docs (Always Free Resources): all tenancies get 1,500 OCPU-hours and 9,000 GB-hours
# of A1 per month (= 2 OCPU / 12 GB all month) and 200 GB of boot+block storage.
# Use one conservative application ceiling even when a paid contract differs.
FREE_CAP = {'ocpus': 2, 'memory_gb': 12, 'storage_gb': 200, 'ocpu_hours': 1500, 'ram_hours': 9000}
ALLOWANCE_MAX_AGE = 86400
HOURS_PER_MONTH = 744

MANUAL, AUTO = 'manual', 'auto'
REGISTER = ('register', 'Đăng ký tài khoản Oracle chính thức (chính chủ, thông tin thật)', MANUAL)
VERIFY = ('verify', 'Xác minh email, điện thoại, thẻ/danh tính theo yêu cầu của Oracle', MANUAL)
UPGRADE = ('upgrade_payg', 'Nâng cấp Pay As You Go trong Console (Oracle có thể tạm ủy quyền thẻ, mất 1–2 ngày)', MANUAL)
ALLOWANCE = ('allowance', 'Kiểm tra hạn mức Always Free còn lại (tự động, chỉ đọc)', AUTO)
PROVISION = ('provision', 'Tạo VPS 2 OCPU / 12 GB', AUTO)

MODES = {
    'free_tier': {'title': 'Free Tier', 'steps': (REGISTER, VERIFY, ALLOWANCE, PROVISION), 'confirm': 'confirmed_free_tier'},
    'payg': {'title': 'PAYG', 'steps': (REGISTER, VERIFY, UPGRADE, ALLOWANCE, PROVISION), 'confirm': 'confirmed_payg_and_zero_cost'},
}
KEEP_ON_SWITCH = ('register', 'verify')  # still valid when the owner moves from Free Tier to PAYG


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def _path(root):
    return pathlib.Path(root) / 'progress.json'


def load(root):
    try: p = json.loads(_path(root).read_text())
    except FileNotFoundError: return {'mode': None, 'done': {}}
    if p.get('mode') not in MODES or not isinstance(p.get('done'), dict): return {'mode': None, 'done': {}}
    return p


def _save(root, p):
    path = _path(root); tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(p, indent=2)); tmp.replace(path)


def select(root, mode):
    if mode not in MODES: raise ValueError('Unknown mode: ' + str(mode))
    p = load(root)
    if p['mode'] == mode: return p
    p = {'mode': mode, 'done': {k: v for k, v in p['done'].items() if k in KEEP_ON_SWITCH}}
    _save(root, p); return p


def _pending(p):
    """First step (excluding provision) not yet done, or None."""
    for sid, _, _ in MODES[p['mode']]['steps']:
        if sid == 'provision': break
        if sid not in p['done']: return sid
    return None


def _mark(root, step, kinds):
    p = load(root)
    if not p['mode']: raise ValueError('Select a mode first')
    steps = {s[0]: s for s in MODES[p['mode']]['steps']}
    if step not in steps or step == 'provision' or steps[step][2] not in kinds:
        raise ValueError('Step cannot be completed here: ' + str(step))
    nxt = _pending(p)
    if nxt != step:
        raise ValueError('Already done' if step in p['done'] else 'Complete earlier steps first: ' + str(nxt))
    p['done'][step] = now().isoformat(); _save(root, p); return p


def complete_manual(root, step):
    """Record that the owner finished a manual step on Oracle's official site."""
    return _mark(root, step, (MANUAL,))


def complete_auto(root, step):
    """Called by allowance.py after a passing read-only check."""
    return _mark(root, step, (AUTO,))


def refresh_allowance(root):
    """Refresh only an already completed check after a successful fresh scan."""
    p = load(root)
    if not p['mode'] or _pending(p) is not None or 'allowance' not in p['done']:
        raise ValueError('Complete the initial allowance check first')
    p['done']['allowance'] = now().isoformat()
    _save(root, p)


def allowance_age(p):
    t = p['done'].get('allowance')
    return None if not t else (now() - datetime.datetime.fromisoformat(t)).total_seconds()


def check_shape(c):
    """Both modes: never request more than the free allocation."""
    if c['ocpus'] > FREE_CAP['ocpus'] or c['memory_gb'] > FREE_CAP['memory_gb'] or c['boot_gb'] > FREE_CAP['storage_gb']:
        raise ValueError('Shape exceeds the Always Free A1 allocation (%d OCPU / %d GB / %d GB storage); extra usage is billed'
                         % (FREE_CAP['ocpus'], FREE_CAP['memory_gb'], FREE_CAP['storage_gb']))


def gate(root, c):
    """Raise ValueError unless every precondition for launching is met."""
    mode = c.get('mode', 'payg')
    if mode not in MODES: raise ValueError('config mode must be free_tier or payg')
    check_shape(c)
    p = load(root)
    if p['mode'] != mode: raise ValueError('Select mode "%s" in the dashboard (or: python modes.py select %s) before provisioning' % (mode, mode))
    nxt = _pending(p)
    if nxt: raise ValueError('Complete step "%s" first' % nxt)
    age = allowance_age(p)
    if age is None or not 0 <= age < ALLOWANCE_MAX_AGE: raise ValueError('Allowance check missing or older than 24h; run it again')
    if c.get(MODES[mode]['confirm']) is not True: raise ValueError('Set %s=true in config.json after checking Console' % MODES[mode]['confirm'])


def describe(root):
    p = load(root); out = {'mode': p['mode'], 'modes': {k: v['title'] for k, v in MODES.items()}, 'steps': [], 'ready': False}
    if not p['mode']: return out
    nxt = _pending(p)
    try: provisioned = json.loads((pathlib.Path(root) / 'state.json').read_text()).get('status') == 'submitted'
    except (FileNotFoundError, ValueError): provisioned = False
    for sid, title, kind in MODES[p['mode']]['steps']:
        done = provisioned if sid == 'provision' else sid in p['done']
        out['steps'].append({'id': sid, 'title': title, 'kind': kind, 'done': done, 'current': sid == (nxt or 'provision') and not done})
    age = allowance_age(p)
    out['ready'] = nxt is None and age is not None and 0 <= age < ALLOWANCE_MAX_AGE
    if nxt is None and not out['ready'] and not provisioned:
        for step in out['steps']:
            if step['id'] in ('allowance', 'provision'):
                step.update(done=False, current=step['id'] == 'allowance')
    return out


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('action', choices=('status', 'select', 'done', 'reset'))
    a.add_argument('value', nargs='?'); a.add_argument('--root', default='.')
    r = a.parse_args()
    try:
        if r.action == 'select': select(r.root, r.value)
        elif r.action == 'done': complete_manual(r.root, r.value)
        elif r.action == 'reset': _path(r.root).unlink(missing_ok=True)
        print(json.dumps(describe(r.root), indent=2, ensure_ascii=False))
    except ValueError as e:
        raise SystemExit(str(e))
