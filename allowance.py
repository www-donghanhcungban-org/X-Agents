"""Read-only Always Free allowance check. Lists existing resources; never creates or changes any.

Estimate only: it counts A1 OCPU/RAM and boot+block storage currently provisioned in the
home-region tenancy against the free allocation. It cannot see billing, so confirm in Console.
"""
import argparse, json, pathlib
import modes

LIVE_EXCLUDED = ('TERMINATED',)


def quantity(value):
    import math
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('OCI inventory has missing or invalid resource sizes')
    return value


def evaluate(used, c):
    """Pure: compare current usage + requested shape with the free allocation."""
    cap = modes.FREE_CAP
    rem = {'ocpus': cap['ocpus'] - used['ocpus'], 'memory_gb': cap['memory_gb'] - used['memory_gb'],
           'storage_gb': cap['storage_gb'] - used['storage_gb']}
    problems = []
    if c['ocpus'] > rem['ocpus']: problems.append('OCPU: need %s, %s left' % (c['ocpus'], rem['ocpus']))
    if c['memory_gb'] > rem['memory_gb']: problems.append('RAM: need %s GB, %s GB left' % (c['memory_gb'], rem['memory_gb']))
    if c['boot_gb'] > rem['storage_gb']: problems.append('Storage: need %s GB, %s GB left' % (c['boot_gb'], rem['storage_gb']))
    # Remaining hours for the month, assuming the shape runs continuously (744h).
    hours = {'verified_free_ocpu_hours': max(0, min(cap['ocpu_hours'], rem['ocpus'] * modes.HOURS_PER_MONTH)),
             'verified_free_ram_hours': max(0, min(cap['ram_hours'], rem['memory_gb'] * modes.HOURS_PER_MONTH)),
             'verified_free_storage_gb': max(0, rem['storage_gb'])}
    return {'ok': not problems, 'problems': problems, 'used': used, 'remaining': rem, 'config_values': hours}


def collect(profile):
    """Sum existing A1 compute and all boot/block volumes across accessible compartments."""
    import oci
    cfg = oci.config.from_file(profile_name=profile)
    return collect_config(oci, cfg)


def collect_config(oci, cfg):
    identity = oci.identity.IdentityClient(cfg)
    compute = oci.core.ComputeClient(cfg)
    block = oci.core.BlockstorageClient(cfg)
    pages = oci.pagination.list_call_get_all_results
    tenancy = cfg['tenancy']
    regions = identity.list_region_subscriptions(tenancy).data
    if not any(r.is_home_region and r.region_name == cfg['region'] and r.status == 'READY' for r in regions):
        raise ValueError('Allowance requires a ready home region')
    comps = [tenancy] + [x.id for x in pages(identity.list_compartments, tenancy, compartment_id_in_subtree=True,
                                              access_level='ACCESSIBLE', lifecycle_state='ACTIVE').data]
    ads = [a.name for a in identity.list_availability_domains(tenancy).data]
    if not ads:
        raise ValueError("No availability domains for boot volume inventory")
    used = {'ocpus': 0.0, 'memory_gb': 0.0, 'storage_gb': 0}
    for comp in comps:
        for i in pages(compute.list_instances, comp).data:
            if i.lifecycle_state not in LIVE_EXCLUDED and i.shape.startswith('VM.Standard.A1'):
                if i.shape_config is None:
                    raise ValueError('Missing A1 shape configuration')
                used['ocpus'] += quantity(i.shape_config.ocpus)
                used['memory_gb'] += quantity(i.shape_config.memory_in_gbs)
        for ad in ads:
            for b in pages(block.list_boot_volumes, ad, comp).data:
                if b.lifecycle_state not in LIVE_EXCLUDED: used['storage_gb'] += quantity(b.size_in_gbs)
        for v in pages(block.list_volumes, comp).data:
            if v.lifecycle_state not in LIVE_EXCLUDED: used['storage_gb'] += quantity(v.size_in_gbs)
    return used


def run(config_path, root='.', write_config=False, collector=collect):
    """Check allowance; on success record the step and optionally refresh config values."""
    from worker import validate, save  # local import: worker imports notify/monitor
    cpath = pathlib.Path(config_path)
    c = json.loads(cpath.read_text())
    p = modes.load(root)
    if not p['mode']: raise ValueError('Select a mode first')
    if c.get('mode', 'payg') != p['mode']: raise ValueError('config.json mode does not match selected mode')
    pending = modes._pending(p)
    if pending not in ('allowance', None): raise ValueError('Complete earlier steps first: ' + str(pending))
    modes.check_shape(c)
    result = evaluate(collector(c.get('profile', 'DEFAULT')), c)
    if not result['ok']: return result
    if write_config:
        c.update(result['config_values']); c['verified_at_utc'] = modes.now().isoformat()
        validate(c)
        for mode in modes.MODES.values():
            c[mode['confirm']] = False
        save(cpath, c)
    if pending == 'allowance':
        modes.complete_auto(root, 'allowance')
    else:
        modes.refresh_allowance(root)
    return result


if __name__ == '__main__':
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument('--config', default='config.json'); a.add_argument('--root', default='.')
    a.add_argument('--write-config', action='store_true', help='store the computed remaining allowance and timestamp in config.json')
    r = a.parse_args()
    try: out = run(r.config, r.root, r.write_config)
    except ValueError as e: raise SystemExit(str(e))
    print(json.dumps(out, indent=2))
    raise SystemExit(0 if out['ok'] else 2)
