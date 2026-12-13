import http.client, json, os, pathlib, tempfile, threading, unittest
from http.server import ThreadingHTTPServer

TOKEN = "t" * 40
_tmp = tempfile.mkdtemp()
os.environ["DASHBOARD_TOKEN"] = TOKEN
os.environ["OCI_DATA_DIR"] = _tmp
import modes  # noqa: E402
import dashboard  # noqa: E402  (reads env at import)


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def req(self, method, path, token=TOKEN):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, headers={"Authorization": "Bearer " + token} if token else {})
        r = c.getresponse(); body = r.read().decode(); c.close()
        return r.status, r.headers, body

    def test_index_is_public_with_security_headers(self):
        s, h, b = self.req("GET", "/", token=None)
        self.assertEqual(s, 200); self.assertIn("OCI Auto VPS", b)
        self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["Cache-Control"], "no-store")

    def test_api_requires_token(self):
        for m, p in (("GET", "/api/status"), ("POST", "/api/start"), ("POST", "/api/stop")):
            self.assertEqual(self.req(m, p, token=None)[0], 401)
            self.assertEqual(self.req(m, p, token="wrong")[0], 401)

    def test_status_when_not_started(self):
        s, _, b = self.req("GET", "/api/status")
        j = json.loads(b)
        self.assertEqual(s, 200)
        self.assertEqual(j["state"]["status"], "not_started"); self.assertFalse(j["running"])

    def test_start_without_config_is_rejected(self):
        s, _, b = self.req("POST", "/api/start")
        self.assertEqual(s, 400); self.assertIn("error", json.loads(b))

    def test_start_refuses_terminal_state(self):
        root = pathlib.Path(dashboard.ROOT)
        cfg = dict(ocpus=2, memory_gb=12, boot_gb=100, verified_free_ocpu_hours=1500, verified_free_ram_hours=9000,
                   verified_free_storage_gb=200, retry_seconds=300, max_attempts=20, confirmed_payg_and_zero_cost=True)
        cfg.update(mode="payg", verified_at_utc="")
        (root / "config.json").write_text(json.dumps(cfg))
        (root / "state.json").write_text(json.dumps({"status": "uncertain"}))
        modes.select(root, "payg")
        for st in ("register", "verify", "upgrade_payg"): modes.complete_manual(root, st)
        modes.complete_auto(root, "allowance")
        try:
            s, _, b = self.req("POST", "/api/start")
            self.assertEqual(s, 400); self.assertIn("Reconcile", json.loads(b)["error"])
        finally:
            for f in ("config.json", "state.json", "progress.json"): (root / f).unlink(missing_ok=True)

    def req_json(self, method, path):
        s, _, b = self.req(method, path); return s, json.loads(b)

    def test_mode_endpoints_walk_the_checklist(self):
        root = pathlib.Path(dashboard.ROOT); (root / "progress.json").unlink(missing_ok=True)
        try:
            self.assertIsNone(self.req_json("GET", "/api/mode")[1]["mode"])
            self.assertEqual(self.req("POST", "/api/mode?mode=bogus")[0], 400)
            self.assertEqual(self.req("POST", "/api/step?id=register")[0], 400)  # no mode yet
            self.assertEqual(self.req("POST", "/api/mode?mode=payg")[0], 200)
            self.assertEqual(self.req("POST", "/api/step?id=verify")[0], 400)  # out of order
            self.assertEqual(self.req("POST", "/api/step?id=register")[0], 200)
            steps = self.req_json("GET", "/api/mode")[1]["steps"]
            self.assertEqual([s["id"] for s in steps if s["done"]], ["register"])
            self.assertEqual([s["id"] for s in steps if s["current"]], ["verify"])
        finally:
            (root / "progress.json").unlink(missing_ok=True)

    def test_start_blocked_until_checklist_complete(self):
        root = pathlib.Path(dashboard.ROOT)
        cfg = dict(mode="free_tier", ocpus=2, memory_gb=12, boot_gb=100, verified_free_ocpu_hours=1488, verified_free_ram_hours=8928,
                   verified_free_storage_gb=200, retry_seconds=300, max_attempts=20, confirmed_free_tier=True)
        (root / "config.json").write_text(json.dumps(cfg))
        try:
            s, j = self.req_json("POST", "/api/start")
            self.assertEqual(s, 400); self.assertIn("Select mode", j["error"])
        finally:
            (root / "config.json").unlink()

    def test_card_endpoint(self):
        s, j = self.req_json("GET", "/api/card?kind=credit")
        self.assertEqual((s, j["verdict"]), (200, "ok"))
        self.assertEqual(self.req_json("GET", "/api/card?kind=debit&pin=1")[1]["verdict"], "avoid")
        self.assertEqual(self.req("GET", "/api/card?kind=nope")[0], 400)
        self.assertEqual(self.req("GET", "/api/card?kind=credit", token=None)[0], 401)

    def test_capacity_endpoint_empty_has_limitations(self):
        s, j = self.req_json("GET", "/api/capacity")
        self.assertEqual((s, j["groups"]), (200, [])); self.assertTrue(j["limitations"])
        self.assertEqual(self.req("GET", "/api/capacity", token=None)[0], 401)

    def test_mode_api_requires_token(self):
        self.assertEqual(self.req("GET", "/api/mode", token=None)[0], 401)
        self.assertEqual(self.req("POST", "/api/allowance", token=None)[0], 401)

    def test_unknown_route(self):
        self.assertEqual(self.req("GET", "/api/nope")[0], 404)
        self.assertEqual(self.req("POST", "/api/nope")[0], 404)


if __name__ == "__main__":
    unittest.main()
