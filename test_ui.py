import pathlib, re, unittest

HTML = pathlib.Path(__file__).with_name("dashboard.html").read_text()
SCRIPT = re.search(r"<script>(.*)</script>", HTML, re.S).group(1)
MARKUP = HTML.replace(SCRIPT, "")


class DashboardPageTests(unittest.TestCase):
    def test_every_id_used_by_script_exists_once(self):
        ids = re.findall(r'id="([\w-]+)"', MARKUP)
        self.assertEqual(len(ids), len(set(ids)), "duplicate ids")
        used = set(re.findall(r"el\('([\w-]+)'\)", SCRIPT))
        self.assertEqual(sorted(used - set(ids)), [])

    def test_five_tabs_each_with_a_panel_and_nav_target(self):
        for k in ("prep", "info", "reg", "vps", "mon"):
            self.assertIn('id="t-%s"' % k, MARKUP); self.assertIn('id="p-%s"' % k, MARKUP)
        gos = set(re.findall(r'data-go="(\w+)"', MARKUP))
        self.assertLessEqual(gos, {"prep", "info", "reg", "vps", "mon"})

    def test_token_is_in_the_always_visible_header(self):
        self.assertRegex(MARKUP, re.compile(r"<header>.*id=\"token\".*</header>", re.S))

    def test_no_external_resources_and_no_dynamic_html_injection(self):
        self.assertNotRegex(HTML, r'(src|href)="https?://[^"]*\.(js|css)')   # CSP allows inline only
        self.assertNotIn("innerHTML", SCRIPT)                                  # all text via textContent

    def test_flow_order_matches_requested_sequence(self):
        order = [m for m in re.findall(r'<button role="tab" id="t-(\w+)"', MARKUP)]
        self.assertEqual(order, ["prep", "info", "reg", "vps", "mon"])


if __name__ == "__main__": unittest.main()
