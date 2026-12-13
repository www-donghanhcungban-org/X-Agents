"""Exercise real Chromium against a synthetic origin with no Oracle traffic."""
import os
import unittest

from registration import private_session


@unittest.skipUnless(os.getenv("TEST_CHROMIUM") == "1", "requires Playwright Chromium")
class PrivateSessionTests(unittest.TestCase):
    def test_isolation_after_error(self):
        from playwright.sync_api import sync_playwright

        def open_fixture(ctx):
            ctx.route("**/*", lambda route: route.fulfill(
                status=200, content_type="text/html", body="<title>Fixture</title>"))
            page = ctx.new_page()
            page.goto("https://fixture.test/")
            return page

        with sync_playwright() as pw:
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                with private_session(pw, headless=True) as first:
                    page = open_fixture(first)
                    page.evaluate("document.cookie = 'marker=1; Max-Age=3600'")
                    page.evaluate("localStorage.setItem('marker', '1')")
                    page.reload()
                    self.assertEqual(page.evaluate("document.cookie"), "marker=1")
                    self.assertEqual(page.evaluate("localStorage.getItem('marker')"), "1")
                    raise RuntimeError("interrupted")
            self.assertTrue(page.is_closed())
            with private_session(pw, headless=True) as second:
                page = open_fixture(second)
                self.assertEqual(page.evaluate("document.cookie"), "")
                self.assertIsNone(page.evaluate("localStorage.getItem('marker')"))
            self.assertTrue(page.is_closed())

    def test_dynamic_form_and_handoff(self):
        from playwright.sync_api import sync_playwright
        from unittest.mock import patch
        import registration as reg
        with sync_playwright() as pw, private_session(pw, headless=True) as ctx:
            ctx.route("**/*", lambda r: r.fulfill(content_type="text/html", body="""
                <label>First Name<input id="name"></label>
                <label>Email<input id="email" disabled></label>
                <label>Phone<input autocomplete="one-time-code" id="otp"></label>
                <label>Last Name<input id="last" value="owner"></label>
                <label>Home Region<select><option value="">Select</option></select></label>
                <div id="stage">Verify my email</div>"""))
            page = ctx.new_page()
            page.goto(reg.SIGNUP)
            cfg = dict(FIRST_NAME='Example', LAST_NAME='Test', PHONE='123', EMAIL='test@example.org',
                       COUNTRY='Vietnam', HOME_REGION='Singapore')
            def tick(_):
                if page.locator('#name').input_value():
                    if page.locator('#email').input_value():
                        page.evaluate("document.querySelector('#stage').textContent='Your account is ready'")
                    else:
                        page.evaluate("""() => {
                            document.querySelector('#email').disabled=false;
                            document.querySelector('select').add(new Option('Singapore','sg'))
                        }""")
            with patch('registration.time.sleep', side_effect=tick), patch('registration.record'), patch(
                    'registration.notify') as notice, patch('builtins.input', return_value='q'):
                self.assertEqual(reg.assist(ctx, cfg, True, True, 1), 'possible_success')
            self.assertEqual(page.locator('#last').input_value(), 'owner')
            self.assertEqual(page.locator('#otp').input_value(), '')
            self.assertEqual(page.locator('select').input_value(), 'sg')
            self.assertEqual(notice.call_count, 2)
            self.assertNotIn(cfg['EMAIL'], str(notice.call_args_list))
