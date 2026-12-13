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
