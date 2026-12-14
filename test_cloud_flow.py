"""Offline OCI lifecycle tests using in-memory service responses."""
import contextlib
import datetime
import fcntl
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import allowance
import capacity
import modes
import monitor
import worker
from test_provisioning import config, fake_oci
from test_capacity import C


class Cloud(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'config.json'
        self.state = self.root / 'state.json'
        self.c = dict(config(), mode='free_tier', ocpus=2, memory_gb=12, confirmed_free_tier=True,
                      verified_free_ocpu_hours=1500, verified_free_ram_hours=9000)
        self.path.write_text(json.dumps(self.c))
        self.cfg = dict(tenancy='ocid1.tenancy.oc1..t', region='home')
        self.sdk = fake_oci()
        self.sdk.identity, self.sdk.core, self.sdk.config, self.sdk.osp_gateway = Mock(), Mock(), Mock(), Mock()
        self.sdk.config.from_file.return_value = self.cfg
        self.ident = self.sdk.identity.IdentityClient.return_value
        self.region = NS(is_home_region=True, region_name='home', status='READY')
        self.ident.list_region_subscriptions.return_value.data = [self.region]
        self.ident.list_compartments.return_value.data = []
        self.ident.list_availability_domains.return_value.data = [NS(name='test-AD-1')]
        self.row = NS(plan_type='FREE_TIER', upgrade_state='PROMO', upgrade_state_details=None)
        self.sdk.osp_gateway.SubscriptionServiceClient.return_value.list_subscriptions.return_value = NS(
            next_page=None, data=NS(items=[self.row]))
        self.client = self.sdk.core.ComputeClient.return_value
        self.net = self.sdk.core.VirtualNetworkClient.return_value
        self.block = self.sdk.core.BlockstorageClient.return_value
        self.block.list_boot_volumes.return_value.data = []
        self.block.list_volumes.return_value.data = []
        self.client.list_instances.return_value.data = []
        self.client.get_image.return_value.data = NS(lifecycle_state='AVAILABLE')
        self.client.list_image_shape_compatibility_entries.return_value.data = [NS(shape=worker.SHAPE)]
        self.net.get_subnet.return_value.data = NS(lifecycle_state='AVAILABLE', prohibit_public_ip_on_vnic=False,
                                                    availability_domain=None)
        self.client.launch_instance.return_value.data = NS(id='vm')
        self.client.get_instance.return_value.data = NS(id='vm', compartment_id=self.c['compartment_id'],
                                                         lifecycle_state='RUNNING', shape=worker.SHAPE)
        self.client.list_vnic_attachments.return_value.data = [NS(lifecycle_state='ATTACHED', vnic_id='nic')]
        self.net.get_vnic.return_value.data.public_ip = '192.0.2.1'
        self.client.list_images.return_value.data = []
        self.net.list_subnets.return_value.data = []
        self.enterContext(patch.dict(sys.modules, oci=self.sdk))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        modes.select(self.root, 'free_tier')
        for step in ('register','verify'):
            modes.complete_manual(self.root, step)
        modes.complete_auto(self.root, 'allowance')
        import base64
        alg = b'ssh-ed25519'
        wire = len(alg).to_bytes(4,'big') + alg + (32).to_bytes(4,'big') + b'x'*32
        (self.root/'key.pub').write_text('ssh-ed25519 ' + base64.b64encode(wire).decode())

    def cli(self, module, *args):
        out = io.StringIO()
        with patch.object(sys, 'argv', [module, *map(str,args)]), contextlib.redirect_stdout(out):
            runpy.run_path(module+'.py', run_name='__main__')
        return out.getvalue()

    def job(self, flag):
        return self.cli('worker', '--config', self.path, '--'+flag)

    def test_preset_prepares_only_the_requested_shape(self):
        with self.assertRaises(SystemExit):
            self.cli('worker', '--config', self.path, '--apply', '--preset', 'a1-2-12-100')
        with self.assertRaises(SystemExit):
            self.cli('worker', '--config', self.path, '--prepare-existing', '--preset', 'a1-4-24-100')
        self.assertEqual(json.loads(self.path.read_text()), self.c)
        self.cli('worker', '--config', self.path, '--prepare-existing', '--preset', 'a1-2-12-100')
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved['ocpus'], saved['memory_gb'], saved['boot_gb']), (2, 12, 100))
        self.assertFalse(saved['confirmed_free_tier'])
        self.assertFalse(saved['confirmed_payg_and_zero_cost'])
        self.client.launch_instance.assert_not_called()

    def test_launch_and_recovery(self):
        self.assertIn('free_verified', self.job('account-status'))
        self.assertIn('passed', self.job('preflight'))
        self.client.launch_instance.assert_not_called()
        self.assertIn('submitted', self.job('apply'))
        self.assertIn('submitted', self.job('apply'))
        self.assertIn('manual_review', self.job('reconcile'))
        self.client.launch_instance.assert_called_once()
        self.assertIn('192.0.2.1', self.cli('monitor','--config',self.path,'--state',self.state))
        self.assertEqual(json.loads(self.state.read_text())['observed']['public_ips'], ['192.0.2.1'])
        self.assertIn('test-AD-1', self.cli('discovery'))

    def test_read_failure_after_acceptance(self):
        self.client.get_instance.side_effect = TimeoutError()
        self.assertIn('monitor failed', self.job('apply'))
        self.assertEqual(json.loads(self.state.read_text())['status'], 'submitted')
        with self.assertRaises(SystemExit):
            self.job('prepare-existing')

    def test_locks_and_unknown_plan(self):
        with self.assertRaises(SystemExit):
            self.job('reconcile')
        with (self.root/'worker.lock').open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.assertRaises(SystemExit):
                self.job('apply')
        self.row.upgrade_state = 'ERROR'
        with self.assertRaises(SystemExit):
            self.job('apply')
        self.sdk.config.from_file.side_effect = TimeoutError()
        with self.assertRaises(SystemExit):
            self.job('apply')
        self.client.launch_instance.assert_not_called()

    def test_prepare_and_target_change(self):
        self.assertIn('home', self.job('prepare-existing'))
        prepared = json.loads(self.path.read_text())
        self.assertFalse(prepared['confirmed_free_tier'])
        prepared.update(confirmed_free_tier=True, name='changed')
        self.path.write_text(json.dumps(prepared))
        with self.assertRaises(SystemExit):
            self.job('apply')
        self.client.launch_instance.assert_not_called()

    def test_invalid_discovery(self):
        for change in [dict(mode='other'), dict(image_id='REPLACE'), dict(availability_domain='REPLACE')]:
            self.ident.list_availability_domains.return_value.data = []
            with self.assertRaises(ValueError):
                worker.prepare_existing(self.sdk,self.cfg,dict(self.c,**change),self.path)
        self.ident.list_availability_domains.return_value.data = [NS(name='test-AD-1')]
        self.block.list_volumes.return_value.data = [NS(lifecycle_state='AVAILABLE',size_in_gbs=1)]
        with self.assertRaisesRegex(ValueError,'Storage'):
            worker.prepare_existing(self.sdk,self.cfg,self.c,self.path)
        for attr, value in [(self.region, 'home'), (self.net.get_subnet.return_value.data,'TERMINATED'),
                            (self.client.get_image.return_value.data,'DISABLED')]:
            with patch.object(attr,'is_home_region' if attr is self.region else 'lifecycle_state',
                              False if attr is self.region else value), self.assertRaises(ValueError):
                worker.preflight(self.sdk,self.c,self.cfg,self.client,self.net)
        with self.assertRaises(ValueError):
            worker.preflight(self.sdk,dict(self.c, availability_domain='absent'),self.cfg,self.client,self.net)

    def test_changed_disk_during_wait(self):
        self.client.launch_instance.side_effect = self.sdk.exceptions.ServiceError(500,'out of host capacity')
        def consume(_):
            self.block.list_boot_volumes.return_value.data = [NS(lifecycle_state='TERMINATING',size_in_gbs=50)]
        with patch('time.sleep',side_effect=consume), self.assertRaises(SystemExit):
            self.job('apply')
        self.client.launch_instance.assert_called_once()
        self.assertEqual(json.loads(self.state.read_text())['pause_reason'],'plan_or_inventory_check_failed')

    def test_config_revoked(self):
        self.client.launch_instance.side_effect = self.sdk.exceptions.ServiceError(429,'rate')
        with patch('time.sleep',side_effect=lambda _: self.path.write_text('{}')), self.assertRaises(SystemExit):
            self.job('apply')
        self.client.launch_instance.assert_called_once()

    def test_inventory(self):
        vm = NS(lifecycle_state='STOPPED',shape=worker.SHAPE,shape_config=NS(ocpus=1,memory_in_gbs=6))
        self.client.list_instances.return_value.data = [vm]
        self.assertEqual(allowance.collect('DEFAULT')['memory_gb'],6)
        vm.shape_config = None
        with self.assertRaises(ValueError):
            allowance.collect('DEFAULT')
        self.client.list_instances.return_value.data = []
        self.block.list_volumes.return_value.data = [NS(lifecycle_state='AVAILABLE',size_in_gbs=None)]
        with self.assertRaises(ValueError):
            allowance.collect('DEFAULT')
        self.ident.list_availability_domains.return_value.data = []
        with self.assertRaises(ValueError):
            allowance.collect('DEFAULT')
        self.region.is_home_region=False
        with self.assertRaises(ValueError):
            allowance.collect('DEFAULT')

    def test_commands(self):
        args = ['--config',self.path,'--root',self.root,'--write-config']
        with self.assertRaises(SystemExit) as exit_code:
            self.cli('allowance',*args)
        self.assertEqual(exit_code.exception.code,0)
        self.assertFalse(json.loads(self.path.read_text())['confirmed_free_tier'])
        self.cli('modes','reset','--root',self.root)
        with self.assertRaises(SystemExit):
            self.cli('allowance',*args)
        self.cli('modes','select','free_tier','--root',self.root)
        self.cli('modes','done','register','--root',self.root)
        with self.assertRaises(SystemExit):
            self.cli('modes','done','register','--root',self.root)
        with self.assertRaises(ValueError):
            modes.refresh_allowance(self.root)
        modes.complete_manual(self.root,'verify')
        modes.complete_auto(self.root,'allowance')
        with patch('modes.allowance_age',return_value=86400):
            self.assertFalse(modes.describe(self.root)['ready'])

    def test_monitor(self):
        with self.assertRaises(ValueError):
            monitor.inspect('DEFAULT','other','vm')
        inspect = Mock(side_effect=[dict(status='STARTING'),dict(status='STOPPED')])
        with patch('monitor.time.sleep') as sleep:
            self.assertEqual(monitor.wait('p','c','vm',inspector=inspect)['status'],'STOPPED')
            sleep.assert_called_once()

    def test_capacity_errors(self):
        self.assertFalse(capacity.stats([{}])['groups'])
        for bad in [dict(C,ocpus=0),dict(C,capacity_auth='bad')]:
            with self.assertRaises(ValueError):
                capacity.probe('p',bad,self.sdk)
        self.sdk.limits = Mock()
        self.sdk.limits.LimitsClient.return_value.get_resource_availability.return_value.data.available=-1
        self.assertIn('quota_error',capacity.remaining(self.sdk,self.cfg,'t','ad',{}))
        for exc in (self.sdk.exceptions.ServiceError(403,'forbidden'), TimeoutError()):
            self.ident.list_availability_domains.side_effect = exc
            self.assertEqual(capacity.probe('p',C)[0]['status'],'ERROR')
        self.ident.list_availability_domains.side_effect = None
        self.ident.list_availability_domains.return_value.data = []
        self.assertEqual(capacity.probe('p',C)[0]['status'],'ERROR')
        self.ident.list_availability_domains.return_value.data = [NS(name='test-AD-1')]
        self.client.create_compute_capacity_report.side_effect = TimeoutError()
        capacity.watch(self.path,self.root,300,max_cycles=1)
        self.assertIn('TimeoutError',self.cli('capacity','once','--config',self.path,'--data',self.root))
        with self.assertRaises(SystemExit):
            self.cli('capacity','watch','--config',self.path,'--data',self.root,'--interval','1')

    def test_bad_job_and_key(self):
        s = worker.load_state(self.state,'fp')
        for changes in [dict(status='oops'),dict(token=s['token'].replace('-','')),
                        dict(status='uncertain'),dict(instance_id='vm'),dict(status='waiting'),
                        dict(status='submitted',attempts=1)]:
            worker.save(self.state,dict(s,first_attempt_at_utc=worker.utcnow().isoformat(),**changes))
            with self.assertRaises(ValueError):
                worker.load_state(self.state,'fp')
        with self.assertRaises(ValueError):
            worker.timestamp(None)
        for c in ([],dict(self.c, fast_wait=1)):
            with self.assertRaises(ValueError):
                worker.validate(c)
        (self.root/'key.pub').write_text('ssh-ed25519 YQ==')
        for change in [dict(name=''),dict(image_id='bad'),dict(profile=''),{}]:
            with self.assertRaises(ValueError):
                worker.launch_inputs(dict(self.c,**change),self.root)
        self.client.list_instances.return_value.data = [NS(id='other',display_name='vm',
            lifecycle_state='RUNNING',freeform_tags={worker.TAG:s['token']})]
        for state in [s,dict(s,instance_id='first',attempts=1)]:
            with self.assertRaises(ValueError):
                worker.reconcile(self.sdk,self.client,self.c,state,self.state)

    def test_retry_limit_and_domain(self):
        s = worker.load_state(self.state,'fp')
        with self.assertRaises(ValueError):
            worker.run_job(self.sdk,self.c,dict(s,next_ad='unknown'),self.state,self.client,None,self.cfg)
        self.c['max_attempts']=1
        self.client.launch_instance.side_effect=self.sdk.exceptions.ServiceError(429,'rate')
        worker.run_job(self.sdk,self.c,s,self.state,self.client,None,self.cfg)
        self.assertEqual(s['pause_reason'],'attempt_limit')
        self.assertEqual(s['status'],'stopped')
