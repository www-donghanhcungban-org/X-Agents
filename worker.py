import argparse, json, pathlib, time, random, uuid, fcntl, hashlib, datetime, math
from notify import notify
from monitor import wait
import modes


def save(path, state):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=2)); tmp.replace(path)


def validate(c):
    keys=('ocpus','memory_gb','boot_gb','verified_free_ocpu_hours','verified_free_ram_hours','verified_free_storage_gb','retry_seconds','max_attempts')
    if any(type(c[k]) not in (int,float) or not math.isfinite(c[k]) for k in keys): raise ValueError('Invalid numeric input')
    if type(c['max_attempts']) is not int or type(c['boot_gb']) is not int: raise ValueError('Expected integer attempts and storage')
    if c['ocpus'] <= 0 or c['memory_gb'] <= 0 or not 50 <= c['boot_gb'] <= 200:
        raise ValueError('Invalid shape')
    if c['ocpus'] * 744 > c['verified_free_ocpu_hours'] or c['memory_gb'] * 744 > c['verified_free_ram_hours'] or c['boot_gb'] > c['verified_free_storage_gb']:
        raise ValueError('Exceeds manually verified remaining free allowance')
    if not 300 <= c['retry_seconds'] <= 3600 or not 1 <= c['max_attempts'] <= 100:
        raise ValueError('Invalid retry limits')


def verification_age(c):
    """Seconds since the manual allowance verification; exits cleanly on bad input."""
    raw=c.get('verified_at_utc')
    if not raw: raise SystemExit('Record current allowance verification timestamp')
    try: t=datetime.datetime.fromisoformat(raw)
    except (TypeError,ValueError): raise SystemExit('verified_at_utc must be an ISO 8601 timestamp')
    if t.tzinfo is None: raise SystemExit('verified_at_utc must include a timezone, e.g. 2026-01-01T00:00:00+00:00')
    return (datetime.datetime.now(datetime.timezone.utc)-t).total_seconds()


def main():
    p=argparse.ArgumentParser(); p.add_argument('--config', default='config.json'); p.add_argument('--apply', action='store_true'); a=p.parse_args()
    c=json.loads(pathlib.Path(a.config).read_text()); validate(c)
    try: modes.check_shape(c)
    except ValueError as e: raise SystemExit(str(e))
    if not a.apply:
        print('Dry run: configuration passes local allowance checks. No cloud calls.')
        print('Mode checklist:', json.dumps(modes.describe('.'),ensure_ascii=False)); return
    try: modes.gate('.',c)
    except ValueError as e: raise SystemExit(str(e))
    import oci
    if not 0 <= verification_age(c) <= 86400: raise SystemExit('Allowance verification expired')
    cfg=oci.config.from_file(profile_name=c.get('profile','DEFAULT'))
    identity=oci.identity.IdentityClient(cfg)
    regions=identity.list_region_subscriptions(cfg['tenancy']).data
    if not any(r.is_home_region and r.region_name==cfg['region'] for r in regions):
        raise SystemExit('OCI profile must target home region')
    client=oci.core.ComputeClient(cfg, retry_strategy=oci.retry.NoneRetryStrategy())
    network=oci.core.VirtualNetworkClient(cfg)
    subnet=network.get_subnet(c['subnet_id']).data
    if subnet.prohibit_public_ip_on_vnic: raise SystemExit('Subnet prohibits public IP')
    path=pathlib.Path('state.json'); lock=open('worker.lock','a'); fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    s=json.loads(path.read_text()) if path.exists() else {'token':str(uuid.uuid4()),'attempts':0,'status':'ready'}
    fingerprint=hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest()
    if s.get('fingerprint',fingerprint)!=fingerprint: raise SystemExit('Configuration changed; reconcile previous job first')
    s['fingerprint']=fingerprint
    if s['status'] in ('submitted','uncertain','stopped'): print(s); return
    save(path,s)
    for _ in range(s['attempts'],c['max_attempts']):
        if verification_age(c)>86400: raise SystemExit('Allowance verification expired during retry')
        instances=oci.pagination.list_call_get_all_results(client.list_instances,c['compartment_id']).data
        if any(i.lifecycle_state not in ('TERMINATED','TERMINATING') and (i.display_name==c['name'] or (i.freeform_tags or {}).get('oci-auto-vps')==s['token']) for i in instances):
            s['status']='stopped'; save(path,s); print('Matching instance exists; stopped'); return
        details=oci.core.models.LaunchInstanceDetails(compartment_id=c['compartment_id'],availability_domain=c['availability_domain'],display_name=c['name'],shape='VM.Standard.A1.Flex',shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(ocpus=c['ocpus'],memory_in_gbs=c['memory_gb']),source_details=oci.core.models.InstanceSourceViaImageDetails(source_type='image',image_id=c['image_id'],boot_volume_size_in_gbs=c['boot_gb'],boot_volume_vpus_per_gb=10),create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=c['subnet_id'],assign_public_ip=True),metadata={'ssh_authorized_keys':pathlib.Path(c['ssh_public_key_file']).read_text().strip()},freeform_tags={'oci-auto-vps':s['token']})
        s['attempts']+=1; s['status']='uncertain'; save(path,s)
        try:
            result=client.launch_instance(details,opc_retry_token=s['token']).data
        except oci.exceptions.ServiceError as e:
            if e.status==429 or (e.status==500 and 'out of host capacity' in e.message.lower()):
                s['status']='ready'; save(path,s); print('Retryable capacity/rate limit:',s['attempts'],flush=True)
                if s['attempts'] < c['max_attempts']: time.sleep(min(3600,c['retry_seconds']*2**min(s['attempts']-1,4))+random.uniform(0,30))
                continue
            raise
        s.update(status='submitted',instance_id=result.id); save(path,s); print(json.dumps(s),flush=True)
        notify('OCI launch accepted; monitoring instance')
        try:
            observed=wait(c.get('profile','DEFAULT'),c['compartment_id'],result.id)
            s['observed']=observed; save(path,s)
            if observed['status']=='RUNNING' and observed['public_ips']:
                notify('OCI VPS Running with public IP: '+', '.join(observed['public_ips'])+'; SSH not yet verified')
        except Exception:
            print('Read-only monitor failed; inspect with monitor.py',flush=True)
        return
    s['status']='stopped'; save(path,s)

if __name__=='__main__': main()
