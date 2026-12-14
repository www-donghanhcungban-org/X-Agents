import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import dashboard as d


@patch.dict(os.environ, AI_SUBS="codex,agy,grok", OPENAI_API_KEY="private", DASHBOARD_TOKEN="private")
@patch.object(d, "read_state", return_value={"token": "private", "status": "waiting", "attempts": 2})
class SubscriptionTests(unittest.TestCase):
    def test_consent_and_manual(self, state):
        with patch("subprocess.run") as run:
            for provider in ("bash", "codex", "agy", "grok", ["codex"]):
                with self.assertRaises(ValueError):
                    d.ask_local({"provider": provider, "question": "status"})
            with patch.dict(os.environ, AI_SUBS=""):
                self.assertEqual(d.ask_local({"provider": "agy", "share": True, "question": "status"})[0], 503)
            code, result = d.ask_local({"provider": "claude", "question": "status"})
            self.assertEqual(code, 200)
            self.assertIn("waiting", result["prompt"])
            self.assertNotIn("private", result["prompt"])
            run.assert_not_called()

    def test_isolation(self, state):
        for provider in d.SUB_CLI:
            def fake(args, **kwargs):
                self.assertEqual(args[2:], [provider, "ask"])
                self.assertNotIn("private", str(kwargs))
                self.assertIn(b"$(date)", kwargs["input"])
                self.assertNotIn("$(date)", str(args))
                self.assertTrue(kwargs["check"])
                kwargs["stdout"].write(b"ok")
            with patch("subprocess.run", side_effect=fake):
                code, result = d.ask_local({"question": "$(date)", "provider": provider, "share": True})
                self.assertEqual((code, result["answer"]), (200, "ok"))

    def test_no_fallback(self, state):
        data = {"question": "status", "provider": "codex", "share": True}
        for error in (subprocess.TimeoutExpired("private", 125), OSError("private"),
                      subprocess.CalledProcessError(1, "private"), None):
            with patch("subprocess.run", side_effect=error) as run:
                code, result = d.ask_local(data)
                self.assertEqual(code, 503)
                self.assertNotIn("private", str(result))
                run.assert_called_once()
                self.assertFalse(d.AI_SLOT.locked())


class LauncherTest(unittest.TestCase):
    @unittest.skipIf(os.geteuid() == 0, "launcher refuses root")
    def test_container_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "podman"
            binary.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            binary.chmod(0o700)
            for provider in d.SUB_CLI:
                for action in ("setup", "login", "ask"):
                    args = subprocess.check_output(
                        ["bash", str(pathlib.Path(__file__).with_name("ai-sub.sh")), provider, action],
                        env={"PATH": tmp + ":/usr/bin:/bin"}, text=True)
                    self.assertIn("xagents-" + provider + ":/home/node:U", args)
                    self.assertNotIn("docker.sock", args)
                    if action == "ask":
                        self.assertIn("--memory=1g", args)
                        self.assertIn("--read-only", args)
                        self.assertIn("--timeout=110", args)
