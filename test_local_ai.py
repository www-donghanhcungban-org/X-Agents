import http.client
import json
import os
import tempfile
import pathlib
import threading
import unittest
from unittest.mock import patch

import dashboard as d


def post_review(server, path):
    conn = http.client.HTTPConnection(*server.server_address, timeout=5)
    conn.request("POST", "/api/" + path, headers={"Authorization": "Bearer " + d.TOKEN})
    response = conn.getresponse()
    result = response.status, json.loads(response.read())
    conn.close()
    return result


class LocalAI(unittest.TestCase):
    def test_dashboard(self):
        with d.ThreadingHTTPServer(("127.0.0.1", 0), d.Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def post(body, token=d.TOKEN):
                    conn = http.client.HTTPConnection(*server.server_address, timeout=5)
                    conn.request("POST", "/api/ai", body, {"Authorization": "Bearer " + token})
                    response = conn.getresponse()
                    result = response.status, json.loads(response.read())
                    conn.close()
                    return result

                with tempfile.TemporaryDirectory() as tmp, patch.object(d, "ROOT", pathlib.Path(tmp)), \
                        patch.object(d, "PROCESS", None):
                    path = d.ROOT / "config.json"
                    path.write_text("{}")
                    self.assertEqual(post_review(server, "review")[0], 400)
                    config = {"mode": "free_tier", "prepared_target": "binding",
                              "confirmed_free_tier": False, "name": "my-vps", "token": "private"}
                    path.write_text(json.dumps(config))
                    code, plan = post_review(server, "review")
                    self.assertEqual(code, 200)
                    self.assertNotIn("token", plan["target"])
                    url = "approve?digest=" + plan["digest"]
                    self.assertEqual(post_review(server, "approve")[0], 400)
                    self.assertEqual(post_review(server, url)[0], 400)
                    self.assertFalse(json.loads(path.read_text())["confirmed_free_tier"])
                    with patch.object(d, "validate_cost"), patch.object(d, "launch_inputs"):
                        self.assertEqual(post_review(server, url), (200, {"ok": True}))
                        self.assertEqual(post_review(server, url)[0], 400)
                    self.assertTrue(json.loads(path.read_text())["confirmed_free_tier"])
                body = json.dumps({"question": "Đang chờ?"})
                self.assertEqual(post(body, "wrong")[0], 401)
                for invalid in ("", "a" * 8193, "[]", "{}", '{"question":" "}',
                                json.dumps({"question": "x" * 601})):
                    self.assertEqual(post(invalid)[0], 400)
                with patch.dict(os.environ, LOCAL_AI="0"):
                    self.assertEqual(post(body)[0], 503)
                with patch.dict(os.environ, LOCAL_AI="1"), d.AI_SLOT:
                    self.assertEqual(post(body)[0], 429)
            finally:
                server.shutdown()
                thread.join()

    @patch.dict(os.environ, LOCAL_AI="1")
    @patch.object(d, "read_state", return_value={"status": "waiting", "attempts": 3,
                                                "token": "private", "pause_reason": "private"})
    @patch("http.client.HTTPConnection")
    def test_ollama(self, client, state):
        conn = client.return_value
        response = conn.getresponse.return_value
        data = {"question": "Tiếp theo?", "config": "private"}
        response.status = 404
        self.assertEqual(d.ask_local(data)[0], 503)
        response.status = 200
        for raw in (b"broken", b'{"message":{"content":" "}}'):
            response.read.return_value = raw
            self.assertEqual(d.ask_local(data)[0], 503)
        response.read.return_value = b'{"message":{"content":"ok"}}'
        code, result = d.ask_local(data)
        self.assertEqual((code, result["answer"], result["context"]["attempts"]), (200, "ok", 3))
        client.assert_called_with("ollama", 11434, timeout=120)
        method, path, payload, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/chat"))
        self.assertNotIn("private", payload)
        self.assertIn("waiting", payload)
        self.assertEqual(json.loads(payload)["messages"][1]["content"], data["question"])
        with patch.dict(os.environ, LOCAL_AI="loopback"):
            self.assertEqual(d.ask_local(data)[0], 200)
            client.assert_called_with("127.0.0.1", 11434, timeout=120)
        conn.request.side_effect = TimeoutError
        self.assertEqual(d.ask_local(data)[0], 503)
        self.assertFalse(d.AI_SLOT.locked())
