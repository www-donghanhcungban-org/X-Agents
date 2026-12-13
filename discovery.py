"""Read-only OCI discovery. Never creates or changes resources."""
import argparse
import json

def discover(profile, compartment=None):
    import oci
    cfg=oci.config.from_file(profile_name=profile)
    identity=oci.identity.IdentityClient(cfg)
    compute=oci.core.ComputeClient(cfg)
    net=oci.core.VirtualNetworkClient(cfg)
    cid=compartment or cfg["tenancy"]
    all_pages=oci.pagination.list_call_get_all_results
    regions=identity.list_region_subscriptions(cfg["tenancy"]).data
    ads=identity.list_availability_domains(cfg["tenancy"]).data
    images=all_pages(compute.list_images,cid,shape="VM.Standard.A1.Flex",operating_system="Canonical Ubuntu").data
    subnets=all_pages(net.list_subnets,cid).data
    return {"region":cfg["region"],"compartment_id":cid,
            "regions":[{"name":r.region_name,"home":r.is_home_region,"status":r.status} for r in regions],
            "availability_domains":[a.name for a in ads],
            "images":[{"id":i.id,"name":i.display_name} for i in images if i.lifecycle_state=="AVAILABLE"],
            "public_subnets":[{"id":s.id,"name":s.display_name,"ad":s.availability_domain} for s in subnets if s.lifecycle_state=="AVAILABLE" and not s.prohibit_public_ip_on_vnic]}

if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("--profile",default="DEFAULT"); p.add_argument("--compartment")
    a=p.parse_args(); print(json.dumps(discover(a.profile,a.compartment),indent=2))
