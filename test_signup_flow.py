"""Synthetic desktop forms and isolated local keys, with no network access."""
import contextlib
import io
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch, PropertyMock

import onboarding as keys
import registration as reg
from registration import LocalTests
from notify import notify


class Desktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.multiple(reg, PRIVATE=self.root, STATE=self.root/'state'))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.page = Mock(url=reg.SIGNUP)
        self.ctx = Mock(pages=[self.page])
        self.env = dict(OCI_REG_FIRST_NAME='A', OCI_REG_LAST_NAME='B', OCI_REG_EMAIL='a@example.org',
                        OCI_REG_PHONE='0901234567',OCI_REG_COUNTRY='Vietnam',OCI_REG_ADDRESS1='1',
                        OCI_REG_CITY='City',OCI_REG_STATE='City',OCI_REG_HOME_REGION='Singapore',
                        OCI_REG_OWNER_CONFIRMED='true', OCI_REG_POSTAL_CODE='70000')
        self.cfg = reg.prepare(self.env)

    def test_config(self):
        self.assertFalse(reg.trusted('https://signup.oraclecloud.com:bad/'))
        for name in ('COUNTRY','FIRST_NAME','POSTAL_CODE'):
            with self.assertRaises(ValueError):
                reg.prepare(dict(self.env, **{'OCI_REG_'+name:''}))
        csv = self.root/'postal.csv'
        csv.write_text('ward,city,postal_code,source\nWard,City,12345,test\n')
        with self.assertRaises(ValueError):
            reg.postal_lookup(csv,'','City')
        self.assertEqual(reg.prepare(dict(self.env,OCI_REG_POSTAL_CSV=str(csv),OCI_REG_WARD='Ward',
                                          OCI_REG_POSTAL_CODE=''))['POSTAL_CODE'],'12345')

    def test_late_fields_and_sensitive_inputs(self):
        p=self.page
        loc=p.get_by_label.return_value
        loc.count.return_value=1
        loc.evaluate.return_value=True
        loc.get_attribute.return_value=''
        loc.input_value.return_value=''
        options=loc.locator.return_value
        options.all_text_contents.return_value=['Vietnam','Singapore']
        options.text_content.return_value='Select'
        self.assertIn('EMAIL',reg.fill_page(p,self.cfg)[0])
        loc.fill.reset_mock()
        loc.get_attribute.return_value='one-time-code'
        loc.input_value.return_value='saved'
        options.text_content.return_value='Singapore'
        self.assertFalse(reg.fill_page(p,self.cfg)[0])
        loc.fill.assert_not_called()
        loc.get_attribute.return_value=''
        options.all_text_contents.return_value=[]
        self.assertIn('EMAIL: existing value retained',reg.fill_page(p,self.cfg)[1])
        loc.evaluate.return_value=False
        self.assertFalse(reg.fill_page(p,self.cfg)[0])
        loc.count.return_value=0
        p.get_by_role.return_value.count.return_value=0
        self.assertFalse(reg.fill_page(p,self.cfg)[0])
        p.url='https://other.example/'
        self.assertEqual(reg.observe(p),'outside_signup')
        self.assertFalse(reg.fill_page(p,self.cfg)[0])

    def test_origin_changes_during_fill(self):
        for count, include_name in [(1,True),(2,True),(1,False),(2,False)]:
            page=Mock()
            type(page).url=PropertyMock(side_effect=[reg.SIGNUP]*count+['https://other.example/'])
            field=page.get_by_label.return_value
            field.count.return_value=1
            field.evaluate.return_value=True
            field.get_attribute.return_value=''
            field.input_value.return_value=''
            field.locator.return_value.all_text_contents.return_value=['Vietnam']
            cfg=dict(COUNTRY='Vietnam')
            if include_name:
                cfg['FIRST_NAME']='Test'
            self.assertIn('Origin changed; stopped',reg.fill_page(page,cfg)[1])
            field.fill.assert_not_called()
            field.select_option.assert_not_called()

    def test_transition_and_dedup(self):
        body=self.page.locator.return_value
        body.inner_text.side_effect=['Verify my email']*2+['card number','registration is pending','your account is ready']
        body.evaluate_all.return_value=['name']
        with patch('registration.time.sleep'), patch('registration.notify') as alert, patch(
                'registration.fill_page',return_value=([],['review'])) as fill, patch('builtins.input',return_value='q'):
            self.assertEqual(reg.assist(self.ctx,self.cfg,True,True,1),'possible_success')
            fill.assert_called_once()
            self.assertEqual(alert.call_count,4)
        self.assertNotIn('a@example.org',reg.STATE.read_text())

    def test_interrupted_browser(self):
        with patch('builtins.input',side_effect=['','q']):
            reg.assist(Mock(pages=[Mock(url='about:blank')]),{},True,False,0)
        with patch('builtins.input',side_effect=['','','q']),patch('registration.observe',return_value='possible_success'):
            reg.assist(self.ctx,{},False,False,1)
        for error in [EOFError(),RuntimeError()]:
            with patch('registration.observe',side_effect=error), patch('builtins.input',side_effect=['','q']):
                if isinstance(error,EOFError):
                    with self.assertRaises(EOFError):
                        reg.assist(self.ctx,{},False,False,1)
                else:
                    reg.assist(self.ctx,{},False,False,1)

    def invoke(self,*args):
        with patch.object(sys,'argv',['registration',*args]):
            reg.main()

    def test_desktop_cli(self):
        self.invoke('--init')
        env=self.root/'.env.registration'
        env.write_text(''.join(k+'='+v+'\n' for k,v in self.env.items()))
        env.chmod(0o644)
        with self.assertRaises(SystemExit):
            self.invoke('--check')
        env.chmod(0o600)
        self.invoke('--check')
        with patch.dict(sys.modules, {'playwright.sync_api': MagicMock()}), patch(
                'registration.fcntl.flock',side_effect=BlockingIOError), self.assertRaises(SystemExit):
            self.invoke('--auto-fill')
        with patch('onboarding.setup',side_effect=ValueError('invalid')),self.assertRaises(SystemExit):
            self.invoke('--setup-vps')
        with patch('registration.unittest.main',side_effect=SystemExit), self.assertRaises(SystemExit):
            self.invoke('--self-test')
        with patch.object(sys,'argv',['registration','--status']),patch('pathlib.Path.home',return_value=self.root):
            runpy.run_path(reg.__file__,run_name='__main__')

    def test_dashboard_no_terminal(self):
        self.invoke('--init')
        with patch('registration.prepare',return_value=self.cfg), patch('registration.assist',side_effect=[EOFError(), 'possible_success']), patch(
                'capacity.load_stats',return_value={'regional_history':[dict(region='home',ranked=True)]}), patch(
                'sys.stdin.isatty',return_value=True), patch('builtins.input',return_value='SETUP'), patch('onboarding.setup') as setup:
            api=MagicMock()
            api.Error=RuntimeError
            with patch.dict(sys.modules,{'playwright.sync_api':api}):
                browser=api.sync_playwright.return_value.__enter__.return_value.chromium.launch.return_value
                ctx=browser.new_context.return_value
                ctx.pages=[self.page]
                self.page.wait_for_timeout.side_effect=RuntimeError()
                ctx.browser.is_connected.return_value=False
                self.invoke('--auto-fill')
                browser.close.assert_called_once()
                self.invoke('--auto')
                setup.assert_called_once()

    def test_mail(self):
        with patch.dict(os.environ,SMTP_HOST='fixture',SMTP_TO='a@example.org',SMTP_FROM='b@example.org'), patch(
                'notify.smtplib.SMTP_SSL',side_effect=TimeoutError()):
            notify('ready')
            self.assertIn('SMTP notification failed',sys.stdout.getvalue())

    def test_private_key_recovery(self):
        key, public, fp = keys.signing_key(self.root)
        key.chmod(0o644)
        with self.assertRaises(ValueError):
            keys.signing_key(self.root)
        key.chmod(0o600)
        public.write_text('unrelated')
        with self.assertRaises(ValueError):
            keys.signing_key(self.root)
        key.unlink()
        with self.assertRaises(ValueError):
            keys.signing_key(self.root)
        (self.root/'vps_ed25519.pub').touch()
        with self.assertRaises(ValueError):
            keys.ssh_key(self.root)
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            keys.setup(self.root,self.root,self.root/'config')

    def test_invalid_profile(self):
        for preview in ('invalid','[DEFAULT]\nfingerprint=abc',
                        '[DEFAULT]\nfingerprint=abc\nuser=ocid1.user.x\ntenancy=ocid1.tenancy.x\nregion=../'):
            with self.assertRaises(ValueError):
                keys.install_profile(self.root/'config',preview,'key','abc')
            self.assertFalse((self.root/'config').exists())

    def test_review_before_launch(self):
        cfg=self.root/'config'
        _,_,fp=keys.signing_key(self.root)
        keys.ssh_key(self.root)
        answers=['[DEFAULT]', 'user=ocid1.user.x', 'tenancy=ocid1.tenancy.x',
                 'region=home-1','fingerprint='+fp,'','APPLY']
        with patch('builtins.input',side_effect=answers), patch('onboarding.subprocess.run') as run, patch(
                'onboarding.signing_key',return_value=(self.root/'api.pem',self.root/'api_public.pem',fp)), patch(
                'onboarding.ssh_key',return_value=self.root/'vps_ed25519.pub'):
            keys.setup(self.root,self.root,cfg)
            self.assertEqual([x.args[0][-1] for x in run.call_args_list],['--prepare-existing','--apply'])
            self.assertIn('region=home-1',cfg.read_text())
        def change(_):
            (self.root/'config.json').write_text('{}')
            return 'APPLY'
        with patch('builtins.input',side_effect=change), patch('onboarding.subprocess.run') as run:
            with self.assertRaises(ValueError):
                keys.setup(self.root,self.root,cfg)
            run.assert_called_once()
