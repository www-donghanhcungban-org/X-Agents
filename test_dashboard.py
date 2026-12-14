import http.client, importlib.util, json, os, pathlib, stat, tempfile, threading, unittest
from unittest.mock import patch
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
        # Safety net: no test may ever touch the real ~/.config/oci-auto-vps
        _d = pathlib.Path(tempfile.mkdtemp())
        cls._guard = patch.multiple(dashboard, TOKEN=TOKEN, ROOT=pathlib.Path(_tmp), REG_ENV=_d / ".env.registration", REG_HISTORY=_d / "registration-history.json")
        cls._guard.start()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); cls._guard.stop()

    def req(self, method, path, token=TOKEN, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Authorization": "Bearer " + token} if token else {}
        if body is not None: h["Content-Type"] = "application/json"
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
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

    def test_dashboard_job_actions(self):
        import sys
        from unittest.mock import Mock
        from types import SimpleNamespace as NS
        from test_provisioning import config
        root = pathlib.Path(tempfile.mkdtemp())
        with patch.object(dashboard, 'ROOT', root), patch.object(dashboard, 'PROCESS', None), patch.dict(
                sys.modules, oci=Mock()), patch.object(dashboard, 'account_stage',return_value='free_verified'):
            self.assertEqual(self.req('POST','/api/account')[0],503)
            (root/'config.json').write_text(json.dumps(dict(config(),mode='free_tier',confirmed_free_tier=True,
                                                          ocpus=2,memory_gb=12)))
            modes.select(root,'free_tier')
            for step in ('register','verify'):
                modes.complete_manual(root,step)
            modes.complete_auto(root,'allowance')
            self.assertTrue(self.req_json('GET','/api/mode')[1]['can_start'])
            self.assertEqual(self.req_json('POST','/api/account')[1]['stage'],'free_verified')
            self.assertEqual(self.req('GET','/api/capacity?shape=no')[0],400)
            with patch('dashboard.subprocess.run') as run:
                for action in ('prepare','allowance','reconcile'):
                    run.return_value=NS(returncode=1,stderr='private')
                    status,_,body=self.req('POST','/api/'+action)
                    self.assertEqual(status,400)
                    self.assertNotIn('private',body)
                    run.return_value=NS(returncode=0,stdout='{"ok":true}')
                    self.assertTrue(self.req_json('POST','/api/'+action)[1]['ok'])
                run.reset_mock()
                self.assertEqual(self.req('POST','/api/prepare?preset=a1-4-24-100')[0],400)
                run.assert_not_called()
                self.assertEqual(self.req('POST','/api/prepare?preset=a1-2-12-100')[0],200)
                self.assertEqual(run.call_args.args[0][-3:],
                                 ['--prepare-existing','--preset','a1-2-12-100'])
                run.return_value=NS(returncode=2,stdout='{"problems":["Storage"]}')
                self.assertIn('Storage',self.req('POST','/api/allowance')[2])
            with patch('dashboard.launch_inputs'), patch('dashboard.subprocess.Popen') as proc:
                proc.return_value.poll.return_value=None
                self.assertEqual(self.req('POST','/api/start')[0],200)
                self.assertIn('--apply',proc.call_args.args[0])
                self.assertEqual(self.req('POST','/api/start')[0],400)
                proc.assert_called_once()
                self.assertEqual(self.req('POST','/api/account')[0],503)
                self.assertEqual(self.req('POST','/api/prepare')[0],400)
                (root/'worker.log').write_text('old\n'+'new\n'*50)
                self.assertNotIn('old',self.req_json('GET','/api/status')[1]['logs'])
                self.req('POST','/api/stop')
                proc.return_value.terminate.assert_called_once()

    def test_approve_and_start_is_bound_to_review_and_preconditions(self):
        import hashlib
        from test_provisioning import config

        with tempfile.TemporaryDirectory() as tmp, patch.object(dashboard, "ROOT", pathlib.Path(tmp)), \
                patch.object(dashboard, "PROCESS", None), patch("dashboard.launch_inputs"), \
                patch("dashboard.subprocess.Popen") as popen:
            root = pathlib.Path(tmp)
            path = root / "config.json"
            target = dict(config(), mode="free_tier", ocpus=2, memory_gb=12,
                          prepared_target="binding", confirmed_free_tier=False)
            path.write_text(json.dumps(target))
            digest = self.req_json("POST", "/api/review")[1]["digest"]
            action = "/api/approve-and-start?digest=" + digest
            self.assertEqual(self.req("POST", action, token="wrong")[0], 401)
            self.assertEqual(self.req("POST", "/api/approve-and-start")[0], 400)
            path.write_text(json.dumps(dict(target, boot_gb=150)))
            self.assertEqual(self.req("POST", action)[0], 400)
            path.write_text(json.dumps(target))
            self.assertEqual(self.req("POST", action)[0], 400)  # checklist incomplete
            modes.select(root, "free_tier")
            for step in ("register", "verify"):
                modes.complete_manual(root, step)
            modes.complete_auto(root, "allowance")
            (root / "state.json").write_text('{"status":"uncertain"}')
            self.assertEqual(self.req("POST", action)[0], 400)
            self.assertFalse(json.loads(path.read_text())["confirmed_free_tier"])
            popen.assert_not_called()
            (root / "state.json").unlink()
            popen.return_value.poll.return_value = None
            self.assertEqual(self.req_json("POST", action), (200, {"ok": True}))
            self.assertTrue(json.loads(path.read_text())["confirmed_free_tier"])
            self.assertEqual(popen.call_args.args[0][-3:],
                             ["--apply", "--config-sha256", hashlib.sha256(path.read_bytes()).hexdigest()])
            self.assertEqual(self.req("POST", action)[0], 400)
            popen.assert_called_once()

    def test_dashboard_without_desktop_dependencies(self):
        import sys, runpy, contextlib, io
        with patch.dict(sys.modules,registration=None), patch.dict(os.environ,{},clear=True), patch(
                'http.server.ThreadingHTTPServer') as srv, contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(dashboard.SCRIPT.with_name('dashboard.py')),run_name='__main__')
            self.assertEqual(srv.call_args.args[0],('127.0.0.1',8080))
        with patch.dict(os.environ,DISPLAY=':0'),patch('os.path.exists',return_value=False), patch(
                'importlib.util.find_spec',return_value=None):
            self.assertFalse(dashboard.reg_info()['can_launch'])
        with self.with_reg_env()[0]:
            dashboard.history_add({'email':'demo@example.org'})
            dashboard.history_delete(dashboard.history_load()[0]['id'])
            self.assertFalse(self.hist.exists())

    PROFILE = dict(first_name="An", last_name='Nguyen "Van" \\ $HOME', email="an@example.com", phone="0912345678", address1="1 Le Loi",
                   address2="", ward="Ben Nghe", city="Quan 1", state="Ho Chi Minh", postal_code="70000", account_name="",
                   home_region="Singapore", owner_confirmed=True)

    def with_reg_env(self):
        d = tempfile.mkdtemp(); path = pathlib.Path(d) / "cfg" / ".env.registration"
        self.hist = path.parent / "registration-history.json"
        both = patch.multiple(dashboard, REG_ENV=path, REG_HISTORY=self.hist)
        return both, path

    def test_profile_saved_private_and_roundtrips_through_assistant_parser(self):
        ctx, path = self.with_reg_env()
        with ctx:
            self.assertEqual(self.req("POST", "/api/registration/profile", body=self.PROFILE)[0], 200)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            if importlib.util.find_spec("dotenv"):
                from dotenv import dotenv_values
                import registration
                env = dotenv_values(path, interpolate=False)
                self.assertEqual(env["OCI_REG_LAST_NAME"], self.PROFILE["last_name"])   # quotes, backslash, $ survive
                self.assertEqual(registration.prepare(env)["POSTAL_CODE"], "70000")
            s, _, b = self.req("GET", "/api/registration"); self.assertTrue(json.loads(b)["saved"])
            self.assertEqual(self.req("POST", "/api/registration/delete")[0], 200)
            self.assertFalse(path.exists())

    def test_profile_rejects_bad_input_and_writes_nothing(self):
        ctx, path = self.with_reg_env()
        with ctx:
            bad = [dict(self.PROFILE, owner_confirmed=False), dict(self.PROFILE, email="nope"), dict(self.PROFILE, postal_code="12"),
                   dict(self.PROFILE, first_name="A\nOCI_REG_COUNTRY=X"), dict(self.PROFILE, address1="x" * 201)]
            for b in bad:
                self.assertEqual(self.req("POST", "/api/registration/profile", body=b)[0], 400, b)
            self.assertFalse(path.exists())
            self.assertEqual(self.req("POST", "/api/registration/profile", body=[1])[0], 400)

    def test_registration_endpoints_require_token(self):
        for m, p in (("GET", "/api/registration"), ("POST", "/api/registration/profile"), ("POST", "/api/registration/launch"), ("POST", "/api/registration/delete")):
            self.assertEqual(self.req(m, p, token=None, body={} if m == "POST" else None)[0], 401)

    def test_launch_requires_saved_profile_and_desktop(self):
        ctx, path = self.with_reg_env()
        with ctx:
            with patch.object(dashboard, "reg_info", return_value=dict(saved=False, can_launch=False, reason="no display", running=False, stage=None)):
                s, _, b = self.req("POST", "/api/registration/launch"); self.assertEqual(s, 400); self.assertIn("no display", b)
            with patch.object(dashboard, "reg_info", return_value=dict(saved=False, can_launch=True, reason=None, running=False, stage=None)):
                self.assertEqual(self.req("POST", "/api/registration/launch")[0], 400)

    def test_launch_starts_autofill_without_a_terminal(self):
        ctx, path = self.with_reg_env()
        with ctx, patch.object(dashboard, "reg_info", return_value=dict(saved=True, can_launch=True, reason=None, running=False, stage=None)), \
             patch.object(dashboard.subprocess, "Popen") as popen:
            self.assertEqual(self.req("POST", "/api/registration/launch")[0], 200)
            argv, kw = popen.call_args[0][0], popen.call_args[1]
            self.assertIn("--auto-fill", argv); self.assertEqual(argv[argv.index("--env") + 1], str(path))
            self.assertIs(kw["stdin"], dashboard.subprocess.DEVNULL)

    def history(self):
        return json.loads(self.req("GET", "/api/registration/history")[2])["entries"]

    def test_history_records_each_save_newest_first_and_dedupes(self):
        ctx, path = self.with_reg_env()
        with ctx:
            self.assertEqual(self.history(), [])
            for name in ("An", "Binh", "An"):
                self.assertEqual(self.req("POST", "/api/registration/profile", body=dict(self.PROFILE, first_name=name))[0], 200)
            rows = self.history()
            self.assertEqual([r["fields"]["first_name"] for r in rows], ["An", "Binh"])   # identical content kept once, newest first
            self.assertNotIn("owner_confirmed", rows[0]["fields"])                          # consent must be given again each time
            self.assertEqual(stat.S_IMODE(self.hist.stat().st_mode), 0o600)

    def test_history_not_written_for_invalid_profiles(self):
        ctx, path = self.with_reg_env()
        with ctx:
            self.req("POST", "/api/registration/profile", body=dict(self.PROFILE, email="bad"))
            self.assertEqual(self.history(), []); self.assertFalse(self.hist.exists())

    def test_history_cap_and_delete_one_and_all(self):
        ctx, path = self.with_reg_env()
        with ctx:
            for i in range(dashboard.HISTORY_MAX + 3):
                self.req("POST", "/api/registration/profile", body=dict(self.PROFILE, first_name="N%d" % i))
            rows = self.history(); self.assertEqual(len(rows), dashboard.HISTORY_MAX)
            self.assertEqual(rows[0]["fields"]["first_name"], "N%d" % (dashboard.HISTORY_MAX + 2))
            self.assertEqual(self.req("POST", "/api/registration/history/delete?id=" + rows[1]["id"])[0], 200)
            self.assertEqual(len(self.history()), dashboard.HISTORY_MAX - 1)
            self.assertEqual(self.req("POST", "/api/registration/history/delete?id=nope")[0], 400)
            self.assertEqual(self.req("POST", "/api/registration/history/delete?id=all")[0], 200)
            self.assertEqual(self.history(), []); self.assertFalse(self.hist.exists())

    def test_deleting_profile_keeps_history_until_deleted_explicitly(self):
        ctx, path = self.with_reg_env()
        with ctx:
            self.req("POST", "/api/registration/profile", body=self.PROFILE)
            self.req("POST", "/api/registration/delete")
            self.assertFalse(path.exists()); self.assertEqual(len(self.history()), 1)

    def test_corrupt_history_is_treated_as_empty(self):
        ctx, path = self.with_reg_env()
        with ctx:
            self.hist.parent.mkdir(parents=True); self.hist.write_text('{"not": "a list"')
            self.assertEqual(self.history(), [])
            self.hist.write_text('[1, {"id": "x"}, {"id": "y", "fields": {"first_name": "Ok"}}]')
            self.assertEqual([r["id"] for r in self.history()], ["y"])

    def test_history_endpoints_require_token(self):
        self.assertEqual(self.req("GET", "/api/registration/history", token=None)[0], 401)
        self.assertEqual(self.req("POST", "/api/registration/history/delete?id=all", token=None)[0], 401)

    def test_unknown_route(self):
        self.assertEqual(self.req("GET", "/api/nope")[0], 404)
        self.assertEqual(self.req("POST", "/api/nope")[0], 404)


if __name__ == "__main__":
    unittest.main()
