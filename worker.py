"""Single-host, fail-closed provisioning for a verified OCI tenancy."""
import modes
import argparse
import base64
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import random
import tempfile
import time
import uuid

from account import PlanBlocked, account_stage, require_payg
from monitor import inspect_with_clients, wait
from notify import notify

SHAPE = "VM.Standard.A1.Flex"
TAG = "oci-auto-vps"
MONTH_HOURS = 744
VERIFICATION_SECONDS = 86400
# Conservative local ceiling for the paid A1 allowance, not a billing API.
LIMITS = {
    "ocpus": (1, 4),
    "memory_gb": (1, 24),
    "boot_gb": (50, 200),
    "verified_free_ocpu_hours": (0, 3000),
    "verified_free_ram_hours": (0, 18000),
    "verified_free_storage_gb": (0, 200),
    "retry_seconds": (300, 3600),
    "max_attempts": (1, 100),
}
TERMINAL = {"submitted", "uncertain", "stopped"}


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Expected timezone-aware ISO 8601 timestamp")
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("Expected timezone-aware ISO 8601 timestamp") from None
    if parsed.utcoffset() is None:
        raise ValueError("Expected timezone-aware ISO 8601 timestamp")
    return parsed


def require_fresh(value, now=None):
    age = ((now or utcnow()) - timestamp(value)).total_seconds()
    if not 0 <= age < VERIFICATION_SECONDS:
        raise ValueError("Verification or retry-token window expired (or in the future)")


def domains(c):
    extra = c.get("fallback_ads", [])
    if not isinstance(extra, list) or any(
            not isinstance(ad, str) or not ad.strip() or ad != ad.strip() for ad in extra):
        raise ValueError("Expected a list of fallback AD names")
    names = [c["availability_domain"], *extra]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate availability domain")
    return names


def validate(c):
    if not isinstance(c, dict):
        raise ValueError("Configuration must be a JSON object")
    if type(c.get("fast_wait", False)) is not bool:
        raise ValueError("Expected boolean fast_wait")
    if "fallback_ads" in c:
        domains(c)
    limits = LIMITS
    if c.get("fast_wait"):
        limits = dict(LIMITS, retry_seconds=(120, 3600), max_attempts=(1, 720))
    for key, (low, high) in limits.items():
        value = c.get(key)
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError("Invalid or out-of-policy numeric field: " + key)
    for key in ("boot_gb", "max_attempts", "retry_seconds"):
        if type(c[key]) is not int:
            raise ValueError("Expected integer: " + key)
    # PAYG conversion alone does not establish the larger A1 allowance.
    if c.get("confirmed_higher_a1_allowance") is not True and (
            c["ocpus"] > 2 or c["memory_gb"] > 12
            or c["verified_free_ocpu_hours"] > 1500
            or c["verified_free_ram_hours"] > 9000):
        raise ValueError("Verify higher A1 allowance separately or use 2 OCPU / 12 GB and 1500 / 9000 hours")
    if (c["ocpus"] * MONTH_HOURS > c["verified_free_ocpu_hours"]
            or c["memory_gb"] * MONTH_HOURS > c["verified_free_ram_hours"]
            or c["boot_gb"] > c["verified_free_storage_gb"]):
        raise ValueError("Exceeds manually verified remaining free allowance")


def verification_age(c):
    """Seconds since the manual allowance verification; exits cleanly on bad input."""
    raw=c.get('verified_at_utc')
    if not raw: raise SystemExit('Record current allowance verification timestamp')
    try: t=datetime.datetime.fromisoformat(raw)
    except (TypeError,ValueError): raise SystemExit('verified_at_utc must be an ISO 8601 timestamp')
    if t.tzinfo is None: raise SystemExit('verified_at_utc must include a timezone, e.g. 2026-01-01T00:00:00+00:00')
    return (datetime.datetime.now(datetime.timezone.utc)-t).total_seconds()


def verify_plan(oci, cfg, root, c):
    if c.get("mode", "payg") == "payg":
        require_payg(oci, cfg, root)
    else:
        stage = account_stage(oci, cfg, root, record_free=True)
        if stage != "free_verified":
            raise PlanBlocked(stage)


def check_allowance(c):
    validate(c)
    mode = c.get("mode", "payg")
    if mode not in modes.MODES or c.get(modes.MODES[mode]["confirm"]) is not True:
        raise ValueError("Manual plan and cost verification required")
    require_fresh(c.get("verified_at_utc"))


def launch_inputs(c, root):
    """Validate immutable launch inputs; a relative key path is config-relative."""
    for key in ("name", "availability_domain", "ssh_public_key_file"):
        v = c.get(key)
        if not isinstance(v, str) or not v.strip() or v == "REPLACE":
            raise ValueError("Missing launch field: " + key)
    for key, prefixes in (
        ("compartment_id", ("ocid1.compartment.", "ocid1.tenancy.")),
        ("subnet_id", ("ocid1.subnet.",)),
        ("image_id", ("ocid1.image.",)),
    ):
        value = c.get(key)
        if (not isinstance(value, str) or not value.startswith(prefixes)
                or any(ch.isspace() for ch in value)):
            raise ValueError("Invalid OCID field: " + key)
    profile = c.get("profile", "DEFAULT")
    if not isinstance(profile, str) or not profile.strip():
        raise ValueError("Invalid OCI profile")
    key = pathlib.Path(c["ssh_public_key_file"]).expanduser()
    if not key.is_absolute():
        key = root / key
    with key.open("r", encoding="utf-8") as handle:
        public_key = handle.read(16385).strip()
    parts = public_key.split()
    allowed = {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256",
               "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521"}
    if len(public_key) > 16384 or len(parts) < 2 or "\n" in public_key or parts[0] not in allowed:
        raise ValueError("Expected one OpenSSH public key, never a private key")
    try:
        wire = base64.b64decode(parts[1], validate=True)
        alg = parts[0].encode("ascii")
        if wire[:4] != len(alg).to_bytes(4, "big") or wire[4:4+len(alg)] != alg or len(wire) <= 4+len(alg):
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("Malformed OpenSSH public key") from None
    return profile, public_key


def fingerprint(c, cfg, key):
    # Bind the actual tenancy and region, not just the editable profile name.
    # Allowance timestamps and retry settings are not part of the launch request.
    launch = {k: c[k] for k in ("compartment_id", "availability_domain", "subnet_id",
                                "image_id", "name", "ocpus", "memory_gb", "boot_gb")}
    if c.get("fallback_ads"):
        launch["fallback_ads"] = c["fallback_ads"]
    launch.update(tenancy=cfg["tenancy"], region=cfg["region"], shape=SHAPE,
                  ssh_sha256=hashlib.sha256(key.encode()).hexdigest())
    return hashlib.sha256(json.dumps(launch, sort_keys=True).encode()).hexdigest()


def save(path, state):
    """Write private state atomically and durably before any mutating API call."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".state-", suffix=".tmp", delete=False) as f:
        temp = pathlib.Path(f.name)
        try:
            json.dump(state, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


def load_state(path, binding):
    if not path.exists():
        return {"version": 2, "token": str(uuid.uuid4()), "fingerprint": binding,
                "attempts": 0, "status": "ready"}
    s = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(s, dict) or s.get("version") != 2:
        raise ValueError("Legacy or invalid state: reconcile in OCI Console; do not blindly delete it")
    if s.get("fingerprint") != binding:
        raise ValueError("Launch identity changed; reconcile previous job first")
    if (s.get("status") not in TERMINAL | {"ready", "waiting", "paused"} or type(s.get("attempts")) is not int
            or not 0 <= s["attempts"] <= 720):
        raise ValueError("Invalid job state; reconcile in OCI Console")
    try:
        if str(uuid.UUID(s["token"])) != s["token"]:
            raise ValueError()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ValueError("Invalid retry token in state") from None
    if s["attempts"] or s["status"] in ("submitted", "uncertain"):
        timestamp(s.get("first_attempt_at_utc"))
        if not s["attempts"]:
            raise ValueError("Invalid attempt count")
    if s["status"] != "submitted" and "instance_id" in s:
        raise ValueError("Existing instance ID cannot be relaunched")
    if s["status"] == "waiting" and (not s["attempts"] or not s.get("next_attempt_at_utc")):
        raise ValueError("Incomplete retry schedule")
    if s["status"] == "submitted" and not (isinstance(s.get("instance_id"), str) and s["instance_id"]):
        raise ValueError("Submitted state missing instance ID")
    if s.get("next_attempt_at_utc") is not None:
        timestamp(s["next_attempt_at_utc"])
    return s


def summary(s):
    return {k: v for k, v in s.items() if k not in ("token", "fingerprint")}


def preflight(oci, c, cfg, client, network):
    """Read-only checks. These do NOT prove pricing, quotas or capacity."""
    identity = oci.identity.IdentityClient(cfg)
    pages = oci.pagination.list_call_get_all_results
    regions = pages(identity.list_region_subscriptions, cfg["tenancy"]).data
    if not any(r.is_home_region and r.region_name == cfg["region"] for r in regions):
        raise ValueError("OCI profile must target the tenancy home region")
    ads = pages(identity.list_availability_domains, cfg["tenancy"]).data
    if not set(domains(c)).issubset({a.name for a in ads}):
        raise ValueError("Availability domain not present in selected region")
    subnet = network.get_subnet(c["subnet_id"]).data
    if subnet.lifecycle_state != "AVAILABLE" or subnet.prohibit_public_ip_on_vnic:
        raise ValueError("Subnet is unavailable or prohibits public IP")
    if subnet.availability_domain and domains(c) != [subnet.availability_domain]:
        raise ValueError("Subnet availability domain mismatch")
    image = client.get_image(c["image_id"]).data
    if image.lifecycle_state != "AVAILABLE":
        raise ValueError("Image is not available")
    compatible = pages(client.list_image_shape_compatibility_entries, c["image_id"]).data
    if not any(entry.shape == SHAPE for entry in compatible):
        raise ValueError("Image does not support Ampere A1")


def matching_instances(oci, client, c, s):
    instances = oci.pagination.list_call_get_all_results(
        client.list_instances, c["compartment_id"]).data
    tagged = [i for i in instances if (i.freeform_tags or {}).get(TAG) == s["token"]]
    # A terminated tagged instance still proves that this job submitted a launch.
    named = [i for i in instances if i.display_name == c["name"]
             and i.lifecycle_state != "TERMINATED"]
    return tagged, named


def reconcile(oci, client, c, s, path):
    """Adopt exactly one tag-matched instance; never resubmit or guess by name."""
    tagged, named = matching_instances(oci, client, c, s)
    if len(tagged) != 1:
        return {"status": s["status"], "tag_matches": len(tagged),
                "name_matches": len(named), "action": "manual_review_no_launch"}
    i = tagged[0]
    if s.get("instance_id") and s["instance_id"] != i.id:
        raise ValueError("Tagged instance does not match saved instance ID")
    if not s["attempts"]:
        raise ValueError("Unexpected tag match before any recorded launch attempt")
    s.pop("next_attempt_at_utc", None)
    s.pop("next_ad", None)
    s.pop("pause_reason", None)
    s.update(status="submitted", instance_id=i.id)
    save(path, s)
    return {"status": "submitted", "instance_id": i.id,
            "lifecycle_state": i.lifecycle_state, "action": "adopted_no_launch"}


def is_retryable(error):
    return error.status == 429 or (
        error.status == 500 and "out of host capacity" in (error.message or "").lower())


def check_live_inventory(oci, cfg, c):
    import allowance
    report = allowance.evaluate(allowance.collect_config(oci, cfg), c)
    if not report["ok"]:
        raise ValueError("Insufficient remaining A1 or storage allowance")


def run_job(oci, c, s, path, client, details, cfg, gate=None, inventory=None):
    if s["status"] in TERMINAL:
        return
    ads = domains(c)
    ad = s.get("next_ad", ads[0])
    if ad not in ads:
        raise ValueError("Saved AD is outside the approved list")
    if s.get("next_attempt_at_utc"):
        delay = (timestamp(s["next_attempt_at_utc"]) - utcnow()).total_seconds()
        if delay > 0:
            time.sleep(delay)
    for _ in range(s["attempts"], c["max_attempts"]):
        try:
            check_allowance(c)
            if gate:
                gate()
            if s.get("first_attempt_at_utc"):
                require_fresh(s["first_attempt_at_utc"])
        except ValueError:
            s.update(status="paused", pause_reason="verification_or_token_expired")
            save(path, s)
            raise
        tagged, named = matching_instances(oci, client, c, s)
        if tagged or named:
            s["status"] = "stopped"
            save(path, s)
            print("Matching instance exists; reconcile before any new job", flush=True)
            return
        try:
            verify_plan(oci, cfg, path.parent, c)
            if inventory:
                inventory()
        except Exception:
            s.update(status="paused", pause_reason="plan_or_inventory_check_failed")
            save(path, s)
            raise
        # A slow read-only request must not let stale approval pass the launch gate.
        try:
            check_allowance(c)
            if gate:
                gate()
            if s.get("first_attempt_at_utc"):
                require_fresh(s["first_attempt_at_utc"])
        except ValueError:
            s.update(status="paused", pause_reason="verification_or_token_expired")
            save(path, s)
            raise
        if not s.get("first_attempt_at_utc"):
            s["first_attempt_at_utc"] = utcnow().isoformat()
        s["attempts"] += 1
        # Keep the same job tag across ADs, but bind each request token to one payload.
        token = s["token"]
        if len(ads) > 1:
            details.availability_domain = ad
            if ad != ads[0]:
                token = str(uuid.uuid5(uuid.UUID(token), ad))
        s.update(status="uncertain", current_ad=ad)
        s.pop("next_ad", None)
        s.pop("next_attempt_at_utc", None)
        s.pop("pause_reason", None)
        save(path, s)
        try:
            result = client.launch_instance(
                details, opc_retry_token=token,
                retry_strategy=oci.retry.NoneRetryStrategy()).data
        except oci.exceptions.ServiceError as error:
            if not is_retryable(error):
                raise
            throttled = error.status == 429
            s["last_error"] = "rate_limit" if throttled else "out_of_capacity"
            if s["attempts"] < c["max_attempts"]:
                if not throttled:
                    ad = ads[(ads.index(ad) + 1) % len(ads)]
                if c.get("fast_wait") and not throttled:
                    delay = c["retry_seconds"] + random.uniform(0, 10)
                else:
                    delay = min(3600, c["retry_seconds"] * 2 ** min(s["attempts"] - 1, 4)
                                + random.uniform(0, 30))
                if throttled:
                    headers = getattr(error, "headers", None) or {}
                    retry = headers.get("Retry-After", headers.get("retry-after"))
                    if retry and str(retry).isdigit():
                        delay = max(delay, int(retry))
                s.update(status="waiting", next_ad=ad,
                         next_attempt_at_utc=(utcnow() + datetime.timedelta(seconds=delay)).isoformat())
                save(path, s)
                print("Retryable capacity/rate limit:", s["attempts"], flush=True)
                time.sleep(delay)
            continue
        s.update(status="submitted", instance_id=result.id)
        save(path, s)
        return
    s["status"] = "stopped"
    s["pause_reason"] = "attempt_limit"
    save(path, s)


def prepare_existing(oci, cfg, c, path):
    """Discover one home-region target, staging only local files."""
    import allowance
    root = path.parent
    if (root / "state.json").exists():
        raise ValueError("Existing job: resume or reconcile it before preparing another")
    mode = c.get("mode")
    if mode not in modes.MODES:
        raise ValueError("Select free_tier or payg in config.json")
    modes.check_shape(c)
    verify_plan(oci, cfg, root, c)
    c = dict(c)
    if c.get("compartment_id") == "REPLACE":
        c["compartment_id"] = cfg["tenancy"]
    comp = c["compartment_id"]
    pages = oci.pagination.list_call_get_all_results
    client = oci.core.ComputeClient(cfg)
    network = oci.core.VirtualNetworkClient(cfg)
    if c.get("subnet_id") == "REPLACE":
        subnets = [x for x in pages(network.list_subnets, comp).data
                   if x.lifecycle_state == "AVAILABLE" and x.prohibit_public_ip_on_vnic is False]
        if len(subnets) != 1:
            raise ValueError("Set subnet_id explicitly: expected one available public subnet")
        c["subnet_id"] = subnets[0].id
    if c.get("availability_domain") == "REPLACE":
        subnet = network.get_subnet(c["subnet_id"]).data
        identity = oci.identity.IdentityClient(cfg)
        ads = sorted(x.name for x in pages(identity.list_availability_domains, cfg["tenancy"]).data)
        if not ads:
            raise ValueError("No AD in home region")
        c["availability_domain"] = subnet.availability_domain or ads[0]
        if not subnet.availability_domain and not c.get("fallback_ads"):
            c["fallback_ads"] = ads[1:]
    if c.get("image_id") == "REPLACE":
        images = pages(client.list_images, comp, shape=SHAPE, operating_system="Canonical Ubuntu").data
        candidates = [x for x in images if x.lifecycle_state == "AVAILABLE"
                      and (x.operating_system_version or "").startswith("24.04")
                      and "aarch64" in x.display_name.lower() and not x.compartment_id]
        if not candidates:
            raise ValueError("Select a compatible Ubuntu ARM image_id explicitly")
        c["image_id"] = max(candidates, key=lambda x: x.time_created).id
    _, key = launch_inputs(c, root)
    preflight(oci, c, cfg, client, network)
    report = allowance.evaluate(allowance.collect_config(oci, cfg), c)
    if not report["ok"]:
        raise ValueError(", ".join(report["problems"]))
    c.update(report["config_values"], verified_at_utc=utcnow().isoformat(),
             confirmed_free_tier=False, confirmed_payg_and_zero_cost=False,
             prepared_target=fingerprint(c, cfg, key))
    validate(c)
    save(path, c)
    progress = modes.select(root, mode)
    for step, _, kind in modes.MODES[mode]["steps"]:
        if kind == modes.MANUAL and step not in progress["done"]:
            modes.complete_manual(root, step)
    if "allowance" in progress["done"]:
        modes.refresh_allowance(root)
    else:
        modes.complete_auto(root, "allowance")
    return dict(region=cfg["region"], ads=domains(c), image=c["image_id"],
                subnet=c["subnet_id"], remaining=report["remaining"],
                confirm_after_review=modes.MODES[mode]["confirm"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default="config.json")
    p.add_argument("--preset", choices=("a1-2-12-100",), help="Shape preset for --prepare-existing only")
    p.add_argument("--config-sha256", help="Expected exact configuration bytes for dashboard launch")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--account-status", action="store_true",
                      help="Check Oracle plan and record a verified Free Tier before upgrading")
    mode.add_argument("--prepare-existing", action="store_true",
                      help="Stage an existing account locally without launching")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--reconcile", action="store_true")
    a = p.parse_args()
    config_path = pathlib.Path(a.config).resolve()
    root = config_path.parent
    raw = config_path.read_bytes()
    if a.config_sha256 is not None and (not a.apply or hashlib.sha256(raw).hexdigest() != a.config_sha256):
        raise SystemExit("Approved configuration changed or launch mode is invalid")
    c = json.loads(raw.decode("utf-8"))
    if a.preset is not None:
        if not a.prepare_existing:
            p.error("--preset requires --prepare-existing")
        c.update(ocpus=2, memory_gb=12, boot_gb=100)
    if a.prepare_existing:
        import oci
        with (root / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cfg = oci.config.from_file(profile_name=c.get("profile", "DEFAULT"))
            try:
                print(json.dumps(prepare_existing(oci, cfg, c, config_path), indent=2))
            except ValueError as error:
                raise SystemExit(str(error)) from None
        return
    if a.account_status:
        import oci
        cfg = oci.config.from_file(profile_name=c.get("profile", "DEFAULT"))
        print(account_stage(oci, cfg, root, record_free=True))
        return
    if not a.reconcile:
        try:
            modes.check_shape(c)
            validate(c)
            if a.apply or a.preflight:
                modes.gate(root, c)
        except ValueError as e:
            raise SystemExit(str(e)) from None
    if not (a.apply or a.preflight or a.reconcile):
        print("Dry run: local allowance checks passed. No cloud calls.")
        print("Mode checklist:", json.dumps(modes.describe(root), ensure_ascii=False))
        return
    if not a.reconcile:
        check_allowance(c)
    profile, public_key = launch_inputs(c, root)
    import oci
    # The same configuration directory uses the same lock, regardless of cwd.
    with (root / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another provisioning or reconciliation process is running") from None
        cfg = oci.config.from_file(profile_name=profile)
        path = root / "state.json"
        if a.reconcile and not path.exists():
            raise ValueError("No job state to reconcile")
        binding = fingerprint(c, cfg, public_key)
        if not a.reconcile and c.get("prepared_target", binding) != binding:
            raise ValueError("Prepared target changed, review configuration")
        s = load_state(path, binding)
        client = oci.core.ComputeClient(cfg, retry_strategy=oci.retry.NoneRetryStrategy())
        network = oci.core.VirtualNetworkClient(cfg)
        if a.reconcile:
            print(json.dumps(reconcile(oci, client, c, s, path), indent=2))
            return
        if a.apply and s["status"] in TERMINAL:
            print(json.dumps(summary(s)), flush=True)
            return
        modes.gate(root, c)
        verify_plan(oci, cfg, root, c)
        preflight(oci, c, cfg, client, network)
        if a.preflight:
            check_live_inventory(oci, cfg, c)
            print("Read-only OCI preflight passed; pricing, quota, capacity and SSH are not verified.")
            return
        details = oci.core.models.LaunchInstanceDetails(
            compartment_id=c["compartment_id"], availability_domain=c["availability_domain"],
            display_name=c["name"], shape=SHAPE,
            shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
                ocpus=c["ocpus"], memory_in_gbs=c["memory_gb"]),
            source_details=oci.core.models.InstanceSourceViaImageDetails(
                source_type="image", image_id=c["image_id"], boot_volume_size_in_gbs=c["boot_gb"],
                boot_volume_vpus_per_gb=10),
            create_vnic_details=oci.core.models.CreateVnicDetails(
                subnet_id=c["subnet_id"], assign_public_ip=True),
            metadata={"ssh_authorized_keys": public_key}, freeform_tags={TAG: s["token"]})
        def current_gate():
            if json.loads(config_path.read_text(encoding="utf-8")) != c:
                raise ValueError("Configuration changed while waiting")
            modes.gate(root, c)

        run_job(oci, c, s, path, client, details, cfg, gate=current_gate,
                inventory=lambda: check_live_inventory(oci, cfg, c))
        print(json.dumps(summary(s)), flush=True)
        if s["status"] == "submitted":
            notify("OCI launch accepted; monitoring instance")
            try:
                observed = wait(profile, c["compartment_id"], s["instance_id"],
                                inspector=lambda _p, compartment, instance: inspect_with_clients(
                                    oci, client, network, compartment, instance))
                s["observed"] = observed
                save(path, s)
                if observed["status"] == "RUNNING" and observed["public_ips"]:
                    notify("OCI VPS Running with public IP: " + ", ".join(observed["public_ips"])
                           + "; SSH not yet verified")
            except Exception:
                print("Read-only monitor failed; inspect with monitor.py", flush=True)


if __name__ == "__main__":
    try:
        main()
    except PlanBlocked as error:
        print("Account blocked:", error, flush=True)
        raise SystemExit(1) from None
    except (ValueError, KeyError) as error:
        # Never echo arbitrary API bodies or credentials.
        print("Configuration/state check failed:", type(error).__name__, flush=True)
        raise SystemExit(1) from None
    except Exception as error:
        print("Worker failed:", type(error).__name__, "; inspect state and OCI Console", flush=True)
        raise SystemExit(1) from None
