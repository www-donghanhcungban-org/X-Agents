"""Read-only instance status and bounded wait. Never launches another instance."""
import argparse, json, pathlib, time

def inspect(profile, compartment, instance_id):
    import oci
    cfg=oci.config.from_file(profile_name=profile)
    compute=oci.core.ComputeClient(cfg)
    network=oci.core.VirtualNetworkClient(cfg)
    return inspect_with_clients(oci, compute, network, compartment, instance_id)

def inspect_with_clients(oci, compute, network, compartment, instance_id):
    i=compute.get_instance(instance_id).data
    if i.compartment_id!=compartment: raise ValueError("Instance compartment mismatch")
    out={"instance_id":i.id,"status":i.lifecycle_state,"shape":i.shape,"public_ips":[]}
    if i.lifecycle_state=="RUNNING":
        attachments=oci.pagination.list_call_get_all_results(compute.list_vnic_attachments,compartment,instance_id=i.id).data
        for a in attachments:
            if a.lifecycle_state=="ATTACHED":
                v=network.get_vnic(a.vnic_id).data
                if v.public_ip: out["public_ips"].append(v.public_ip)
    return out

def wait(profile, compartment, instance_id, timeout=600, inspector=None):
    deadline=time.monotonic()+timeout
    while True:
        status=(inspector or inspect)(profile,compartment,instance_id)
        if status["status"] in ("TERMINATED","TERMINATING","STOPPED") or (status["status"]=="RUNNING" and status["public_ips"]) or time.monotonic()>=deadline:
            return status
        time.sleep(min(15, max(0, deadline-time.monotonic())))

if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("--config",default="config.json"); p.add_argument("--state",default="state.json")
    a=p.parse_args(); c=json.loads(pathlib.Path(a.config).read_text()); s=json.loads(pathlib.Path(a.state).read_text())
    print(json.dumps(inspect(c.get("profile","DEFAULT"),c["compartment_id"],s["instance_id"]),indent=2))
