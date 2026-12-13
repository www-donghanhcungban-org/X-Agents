"""Read-only Oracle plan checks. Keep only a local receipt of the Free Tier step."""
from datetime import datetime, timezone
import hashlib
import json


class PlanBlocked(ValueError):
    pass


def account_stage(oci, cfg, root, *, record_free=False):
    tenancy, region = cfg["tenancy"], cfg["region"]
    regions = oci.identity.IdentityClient(cfg).list_region_subscriptions(tenancy).data
    if not any(r.is_home_region and r.region_name == region and r.status == "READY"
               for r in regions):
        return "home_region_not_ready"
    client = oci.osp_gateway.SubscriptionServiceClient(cfg)
    response = client.list_subscriptions(osp_home_region=region, compartment_id=tenancy)
    rows = response.data.items
    if response.next_page or len(rows) != 1:
        return "subscription_ambiguous"
    row = rows[0]
    binding = hashlib.sha256(json.dumps([tenancy, region]).encode()).hexdigest()
    receipt = root / "free-tier.json"
    if receipt.exists():
        if json.loads(receipt.read_text(encoding="utf-8")) != {"v": 1, "binding": binding}:
            return "account_mismatch"
    if row.upgrade_state == "ERROR" or row.upgrade_state_details:
        return "upgrade_error"
    if row.upgrade_state == "SUBMITTED":
        return "upgrade_pending"
    if row.plan_type == "FREE_TIER" and row.upgrade_state == "PROMO":
        if record_free and not receipt.exists():
            # Exclusive creation prevents concurrent checks overwriting a different tenancy.
            with receipt.open("x", encoding="utf-8") as f:
                json.dump({"v": 1, "binding": binding}, f)
        return "free_verified" if receipt.exists() else "record_free_first"
    if row.plan_type == "PAYG" and row.upgrade_state == "UPGRADED":
        # Oracle defines this as the date of FREE_TIER -> PAYG conversion.
        upgraded = getattr(row, "time_plan_upgrade", None)
        if upgraded is not None:
            if (not isinstance(upgraded, datetime) or upgraded.utcoffset() is None
                    or upgraded > datetime.now(timezone.utc)):
                return "unknown_plan"
            return "payg_verified"
        return "payg_verified" if receipt.exists() else "missing_free_history"
    return "unknown_plan"


def require_payg(oci, cfg, root):
    stage = account_stage(oci, cfg, root)
    if stage != "payg_verified":
        raise PlanBlocked(stage)
