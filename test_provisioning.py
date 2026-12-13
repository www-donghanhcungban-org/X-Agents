"""Offline regression tests; no SDK installation or live cloud calls."""
import base64
import datetime
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import worker


class ServiceError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def config():
    return dict(confirmed_higher_a1_allowance=True, ocpus=4, memory_gb=24, boot_gb=200,
                verified_free_ocpu_hours=3000, verified_free_ram_hours=18000,
                verified_free_storage_gb=200, retry_seconds=300, max_attempts=2,
                confirmed_payg_and_zero_cost=True, verified_at_utc=worker.utcnow().isoformat(),
                name="test-vps", availability_domain="test-AD-1",
                compartment_id="ocid1.compartment.oc1..fixture", subnet_id="ocid1.subnet.oc1..fixture",
                image_id="ocid1.image.oc1..fixture", ssh_public_key_file="key.pub")


def fake_oci():
    return NS(pagination=NS(list_call_get_all_results=lambda fn, *a, **kw: fn(*a, **kw)),
              retry=NS(NoneRetryStrategy=lambda: "no-retry"),
              exceptions=NS(ServiceError=ServiceError))


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.path = self.root / "state.json"
        self.c = config()
        self.s = worker.load_state(self.path, "binding")
        self.oci = fake_oci()
        self.client = Mock()
        self.client.list_instances.return_value = NS(data=[])
        self.client.launch_instance.return_value = NS(data=NS(id="instance"))
        self.details = object()
        gate = patch("worker.require_payg")
        self.gate = gate.start()
        self.addCleanup(gate.stop)

    def run_job(self):
        worker.run_job(self.oci, self.c, self.s, self.path, self.client, self.details, {})

    @patch("worker.time.sleep")
    def test_plan_rechecked_after_rate_limit(self, sleep):
        self.client.launch_instance.side_effect = ServiceError(429, "limit")
        self.gate.side_effect = [None, worker.PlanBlocked("upgrade_pending")]
        with self.assertRaises(worker.PlanBlocked):
            self.run_job()
        self.client.launch_instance.assert_called_once()
        self.assertEqual(self.gate.call_count, 2)

    def test_default_budget_and_explicit_higher_allowance(self):
        legacy = self.c.copy()
        del legacy["confirmed_higher_a1_allowance"]
        with self.assertRaises(ValueError):
            worker.check_allowance(legacy)
        for flag in (False, 1, "true", None):
            with self.assertRaises(ValueError):
                worker.check_allowance(dict(legacy, confirmed_higher_a1_allowance=flag))
        standard = dict(legacy, ocpus=2, memory_gb=12, verified_free_ocpu_hours=1500,
                        verified_free_ram_hours=9000)
        worker.check_allowance(standard)
        for key, value in (("verified_free_ocpu_hours", 1487),
                           ("verified_free_ram_hours", 8927),
                           ("verified_free_storage_gb", 199)):
            with self.assertRaises(ValueError):
                worker.check_allowance(dict(standard, **{key: value}))

    def test_paid_ceiling_and_manual_verification(self):
        worker.check_allowance(self.c)
        for field, value in [("verified_free_storage_gb", 201), ("ocpus", True),
                             ("verified_free_ocpu_hours", 3001), ("memory_gb", 25),
                             ("retry_seconds", 300.5), ("ocpus", float("inf"))]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                worker.validate(dict(self.c, **{field: value}))
        with self.assertRaises(ValueError):
            worker.check_allowance(dict(self.c, confirmed_payg_and_zero_cost=False))

    def test_timestamp_validation(self):
        now = worker.utcnow()
        for v in ("", "2026-01-01", "not-a-date",
                  (now + datetime.timedelta(seconds=1)).isoformat(),
                  (now - datetime.timedelta(hours=24)).isoformat()):
            with self.subTest(value=v), self.assertRaises(ValueError):
                worker.require_fresh(v, now)

    def test_relative_public_key_and_identity_binding(self):
        alg = b"ssh-ed25519"
        wire = len(alg).to_bytes(4, "big") + alg + (32).to_bytes(4, "big") + b"a"*32
        (self.root / "key.pub").write_text("ssh-ed25519 " + base64.b64encode(wire).decode() + " test\n")
        _, key = worker.launch_inputs(self.c, self.root)
        cfg = {"tenancy": "one", "region": "home"}
        fp = worker.fingerprint(self.c, cfg, key)
        self.assertNotEqual(fp, worker.fingerprint(self.c, dict(cfg, tenancy="two"), key))
        self.assertNotEqual(fp, worker.fingerprint(self.c, cfg, key+" changed"))
        self.assertEqual(fp, worker.fingerprint(dict(self.c, verified_at_utc="updated"), cfg, key))
        (self.root / "key.pub").write_text("-----BEGIN PRIVATE KEY-----")
        with self.assertRaises(ValueError):
            worker.launch_inputs(self.c, self.root)

    def test_state_is_uncertain_before_launch_and_submitted_after(self):
        def launch(*args, **kwargs):
            persisted = json.loads(self.path.read_text())
            self.assertEqual(persisted["status"], "uncertain")
            self.assertEqual(kwargs["opc_retry_token"], persisted["token"])
            self.assertEqual(kwargs["retry_strategy"], "no-retry")
            return NS(data=NS(id="instance"))
        self.client.launch_instance.side_effect = launch
        self.run_job()
        self.assertEqual(worker.load_state(self.path, "binding")["status"], "submitted")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("token", worker.summary(self.s))

    def test_network_failure_blocks_resubmission(self):
        self.client.launch_instance.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.run_job()
        self.s = worker.load_state(self.path, "binding")
        self.assertEqual(self.s["status"], "uncertain")
        self.run_job()
        self.client.launch_instance.assert_called_once()

    @patch("worker.time.sleep")
    def test_capacity_retry_reuses_token(self, sleep):
        self.client.launch_instance.side_effect = [
            ServiceError(500, "Out of host capacity"), NS(data=NS(id="instance"))]
        self.run_job()
        calls = self.client.launch_instance.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].kwargs["opc_retry_token"], calls[1].kwargs["opc_retry_token"])
        self.assertEqual(self.s["status"], "submitted")
        sleep.assert_called_once()

    def test_wait_is_durable_and_restart_honors_schedule(self):
        self.client.launch_instance.side_effect = ServiceError(500, 'Out of host capacity')
        with patch('worker.time.sleep', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError): self.run_job()
        saved = worker.load_state(self.path, 'binding')
        self.assertEqual(saved['status'], 'waiting')
        self.assertEqual(saved['last_error'], 'out_of_capacity')
        self.assertGreater(worker.timestamp(saved['next_attempt_at_utc']), worker.utcnow())
        self.client.launch_instance.reset_mock()
        with patch('worker.time.sleep', side_effect=InterruptedError) as sleep:
            with self.assertRaises(InterruptedError):
                worker.run_job(self.oci, self.c, saved, self.path, self.client, self.details, {})
        self.assertGreater(sleep.call_args.args[0], 0)
        self.client.launch_instance.assert_not_called()

    def test_expired_checklist_pauses_before_launch(self):
        gate = Mock(side_effect=ValueError('expired'))
        with self.assertRaises(ValueError):
            worker.run_job(self.oci, self.c, self.s, self.path, self.client, self.details, {}, gate=gate)
        self.assertEqual(worker.load_state(self.path, 'binding')['status'], 'paused')
        self.client.launch_instance.assert_not_called()

    def test_checklist_rechecked_after_slow_account_check(self):
        gate = Mock(side_effect=[None, ValueError('expired')])
        with self.assertRaises(ValueError):
            worker.run_job(self.oci, self.c, self.s, self.path, self.client, self.details, {}, gate=gate)
        self.assertEqual(worker.load_state(self.path, 'binding')['status'], 'paused')
        self.client.launch_instance.assert_not_called()

    @patch("worker.time.sleep")
    def test_fast_rotation_and_throttle(self, sleep):
        self.c.update(fast_wait=True, retry_seconds=120, max_attempts=5,
                      fallback_ads=["AD-B"])
        self.details = NS(freeform_tags={worker.TAG: self.s["token"]})
        seen = []
        def launch(details, **kw):
            seen.append((details.availability_domain, kw["opc_retry_token"]))
            self.assertEqual(details.freeform_tags[worker.TAG], self.s["token"])
            if len(seen) == 2:
                error = ServiceError(429, "limit")
                error.headers = {"Retry-After": "600"}
                raise error
            if len(seen) < 4:
                raise ServiceError(500, "Out of host capacity")
            return NS(data=NS(id="one"))
        self.client.launch_instance.side_effect = launch
        self.run_job()
        self.assertEqual([a for a, _ in seen], ["test-AD-1", "AD-B", "AD-B", "test-AD-1"])
        self.assertEqual(seen[0], seen[3])
        self.assertEqual(seen[1], seen[2])
        self.assertNotEqual(seen[0][1], seen[1][1])
        self.assertEqual(sleep.call_args_list[1].args[0], 600)
        self.assertTrue(120 <= sleep.call_args.args[0] <= 130)
        self.assertEqual(self.s["status"], "submitted")

    def test_fast_policy_and_binding(self):
        for extras in (["test-AD-1"], "AD-B", [""], [None]):
            with self.assertRaises(ValueError):
                worker.validate(dict(self.c, fallback_ads=extras))
        with self.assertRaises(ValueError):
            worker.validate(dict(self.c, fast_wait=True, retry_seconds=119))
        cfg = dict(tenancy="t", region="home")
        self.assertNotEqual(worker.fingerprint(self.c, cfg, "key"),
                            worker.fingerprint(dict(self.c, fallback_ads=["B"]), cfg, "key"))

    def test_other_service_error_blocks(self):
        self.client.launch_instance.side_effect = ServiceError(500, "Internal error")
        with self.assertRaises(ServiceError):
            self.run_job()
        self.assertEqual(worker.load_state(self.path, "binding")["status"], "uncertain")
        self.client.launch_instance.assert_called_once()

    def test_expired_token_blocks_even_with_fresh_allowance(self):
        self.s.update(attempts=1, first_attempt_at_utc=(
            worker.utcnow() - datetime.timedelta(hours=25)).isoformat())
        worker.save(self.path, self.s)
        with self.assertRaises(ValueError):
            self.run_job()
        self.client.launch_instance.assert_not_called()

    def test_duplicate_name_blocks_even_while_terminating(self):
        self.client.list_instances.return_value = NS(data=[
            NS(id="existing", display_name=self.c["name"], lifecycle_state="TERMINATING", freeform_tags={})])
        self.run_job()
        self.assertEqual(self.s["status"], "stopped")
        self.client.launch_instance.assert_not_called()

    def test_reconcile_exact_tag_only(self):
        self.s.update(status="uncertain", attempts=1, first_attempt_at_utc=worker.utcnow().isoformat())
        worker.save(self.path, self.s)
        i = NS(id="existing", display_name=self.c["name"], lifecycle_state="RUNNING", freeform_tags={})
        self.client.list_instances.return_value = NS(data=[i])
        self.assertEqual(worker.reconcile(self.oci, self.client, self.c, self.s, self.path)["action"],
                         "manual_review_no_launch")
        self.assertEqual(worker.load_state(self.path, "binding")["status"], "uncertain")
        i.freeform_tags = {worker.TAG: self.s["token"]}
        self.assertEqual(worker.reconcile(self.oci, self.client, self.c, self.s, self.path)["action"],
                         "adopted_no_launch")
        self.assertEqual(worker.load_state(self.path, "binding")["instance_id"], "existing")
        self.client.launch_instance.assert_not_called()

    def test_legacy_or_changed_binding_fails_closed(self):
        worker.save(self.path, self.s)
        with self.assertRaises(ValueError):
            worker.load_state(self.path, "other")
        self.path.write_text('{"status":"ready"}')
        with self.assertRaises(ValueError):
            worker.load_state(self.path, "binding")

    def test_prepare_existing_without_launch(self):
        cfg = dict(tenancy="ocid1.tenancy.oc1..t", region="home")
        c = dict(self.c, mode="payg", ocpus=2, memory_gb=12, availability_domain="REPLACE",
                 image_id="REPLACE", subnet_id="REPLACE", compartment_id="REPLACE")
        path = self.root / "config.json"
        self.oci.core = Mock()
        self.oci.identity = Mock()
        ident = self.oci.identity.IdentityClient.return_value
        ident.list_region_subscriptions.return_value.data = [NS(is_home_region=True, region_name="home")]
        ident.list_availability_domains.return_value.data = [NS(name="B"), NS(name="A")]
        net = self.oci.core.VirtualNetworkClient.return_value
        subnet = NS(id=self.c["subnet_id"], availability_domain=None,
                    lifecycle_state="AVAILABLE", prohibit_public_ip_on_vnic=False)
        net.list_subnets.return_value.data = [subnet]
        net.get_subnet.return_value.data = subnet
        cli = self.oci.core.ComputeClient.return_value
        img = NS(id=self.c["image_id"], lifecycle_state="AVAILABLE", compartment_id=None,
                 operating_system_version="24.04", display_name="Ubuntu-aarch64", time_created=1)
        cli.list_images.return_value.data = [img]
        cli.get_image.return_value.data = img
        cli.list_image_shape_compatibility_entries.return_value.data = [NS(shape=worker.SHAPE)]
        with patch("worker.launch_inputs", return_value=("DEFAULT", "key")), patch(
                "allowance.collect_config", return_value=dict(ocpus=0, memory_gb=0, storage_gb=0)):
            result = worker.prepare_existing(self.oci, cfg, c, path)
            self.assertEqual(result["ads"], ["A","B"])
            prepared = json.loads(path.read_text())
            self.assertFalse(prepared["confirmed_payg_and_zero_cost"])
            self.assertTrue(worker.modes.describe(self.root)["ready"])
            net.list_subnets.return_value.data.append(subnet)
            with self.assertRaisesRegex(ValueError, "subnet_id"):
                worker.prepare_existing(self.oci, cfg, c, path)
            self.assertEqual(json.loads(path.read_text()), prepared)
        cli.launch_instance.assert_not_called()

    def test_preflight_is_read_only_and_rejects_image(self):
        identity = Mock()
        identity.list_region_subscriptions.return_value = NS(data=[NS(is_home_region=True, region_name="home")])
        identity.list_availability_domains.return_value = NS(data=[NS(name=self.c["availability_domain"])])
        self.oci.identity = NS(IdentityClient=lambda cfg: identity)
        network = Mock()
        network.get_subnet.return_value = NS(data=NS(lifecycle_state="AVAILABLE",
                prohibit_public_ip_on_vnic=False, availability_domain=None))
        self.client.get_image.return_value = NS(data=NS(lifecycle_state="AVAILABLE"))
        self.client.list_image_shape_compatibility_entries.return_value = NS(data=[NS(shape=worker.SHAPE)])
        cfg = {"tenancy": "test", "region": "home"}
        worker.preflight(self.oci, self.c, cfg, self.client, network)
        identity.list_availability_domains.return_value.data.append(NS(name="AD-B"))
        network.get_subnet.return_value.data.availability_domain = self.c["availability_domain"]
        with self.assertRaisesRegex(ValueError, "Subnet"):
            worker.preflight(self.oci, dict(self.c, fallback_ads=["AD-B"]), cfg, self.client, network)
        self.client.list_image_shape_compatibility_entries.return_value = NS(data=[])
        with self.assertRaises(ValueError):
            worker.preflight(self.oci, self.c, cfg, self.client, network)
        self.client.launch_instance.assert_not_called()


if __name__ == "__main__":
    unittest.main()
