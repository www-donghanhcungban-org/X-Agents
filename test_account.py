from datetime import datetime, timedelta, timezone
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from account import account_stage, require_payg, PlanBlocked


class AccountTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(tenancy="tenant", region="home")
        self.oci = Mock()
        self.home = NS(region_name="home", is_home_region=True, status="READY")
        identity = self.oci.identity.IdentityClient.return_value
        identity.list_region_subscriptions.return_value.data = [self.home]
        self.row = NS(plan_type="FREE_TIER", upgrade_state="PROMO",
                      upgrade_state_details=None, billing_address="private")
        self.response = NS(next_page=None, data=NS(items=[self.row]))
        self.api = self.oci.osp_gateway.SubscriptionServiceClient.return_value.list_subscriptions
        self.api.return_value = self.response

    def check(self):
        return account_stage(self.oci, self.cfg, self.root, record_free=True)

    def gate(self):
        require_payg(self.oci, self.cfg, self.root)

    def test_free_pending_paid(self):
        self.assertRaises(PlanBlocked, self.gate)
        self.assertFalse((self.root / "free-tier.json").exists())
        self.assertEqual(self.check(), "free_verified")
        self.api.assert_called_with(osp_home_region="home", compartment_id="tenant")
        receipt = (self.root / "free-tier.json").read_text()
        for field in ("private", "tenant", "home"):
            self.assertNotIn(field, receipt)
        self.row.plan_type = "PAYG"
        for state in ("SUBMITTED", "ERROR", None, "PROMO", "UNKNOWN_ENUM_VALUE"):
            self.row.upgrade_state = state
            self.assertRaises(PlanBlocked, self.gate)
        self.row.upgrade_state = "UPGRADED"
        self.gate()
        self.cfg["tenancy"] = "another"
        self.assertEqual(self.check(), "account_mismatch")
        self.assertRaises(PlanBlocked, self.gate)

    def test_paid_without_free_history(self):
        self.row.plan_type = "PAYG"
        self.row.upgrade_state = "UPGRADED"
        self.assertEqual(self.check(), "missing_free_history")
        self.assertRaises(PlanBlocked, self.gate)

    def test_existing_payg_requires_valid_conversion_history(self):
        self.row.plan_type = "PAYG"
        self.row.upgrade_state = "UPGRADED"
        now = datetime.now(timezone.utc)
        for value in (now + timedelta(days=1), "yesterday", now.replace(tzinfo=None)):
            self.row.time_plan_upgrade = value
            self.assertRaises(PlanBlocked, self.gate)
        self.row.time_plan_upgrade = now - timedelta(days=1)
        self.gate()
        self.row.upgrade_state = "SUBMITTED"
        self.assertRaises(PlanBlocked, self.gate)

    def test_ambiguous_and_unavailable(self):
        self.check()
        self.row.plan_type = "PAYG"
        self.row.upgrade_state = "UPGRADED"
        for rows in ([], [self.row, self.row]):
            self.response.data.items = rows
            self.assertRaises(PlanBlocked, self.gate)
        self.response.data.items = [self.row]
        self.response.next_page = "more"
        self.assertRaises(PlanBlocked, self.gate)
        self.response.next_page = None
        self.home.status = "IN_PROGRESS"
        self.assertRaises(PlanBlocked, self.gate)
        self.home.status = "READY"
        self.api.side_effect = PermissionError()
        self.assertRaises(PermissionError, self.gate)
