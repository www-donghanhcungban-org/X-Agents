import io, unittest, urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch, MagicMock
from notify import notify

class NotifyTests(unittest.TestCase):
    @patch.dict("os.environ", {}, clear=True)
    @patch("notify.urllib.request.urlopen")
    @patch("notify.smtplib.SMTP_SSL")
    def test_noop_without_config(self, smtp, urlopen):
        notify("hi"); smtp.assert_not_called(); urlopen.assert_not_called()

    @patch.dict("os.environ", {"TELEGRAM_TOKEN": "SECRET-TOKEN", "TELEGRAM_CHAT_ID": "1"}, clear=True)
    @patch("notify.urllib.request.urlopen")
    def test_telegram_sends_message(self, urlopen):
        notify("hello")
        req = urlopen.call_args[0][0]
        self.assertIn("/botSECRET-TOKEN/sendMessage", req.full_url)
        self.assertIn(b"hello", req.data)

    @patch.dict("os.environ", {"TELEGRAM_TOKEN": "SECRET-TOKEN", "TELEGRAM_CHAT_ID": "1"}, clear=True)
    @patch("notify.urllib.request.urlopen", side_effect=urllib.error.URLError("boom SECRET-TOKEN"))
    def test_failure_is_swallowed_and_secret_not_logged(self, _):
        out = io.StringIO()
        with redirect_stdout(out): notify("x")
        self.assertIn("Telegram notification failed", out.getvalue())
        self.assertNotIn("SECRET-TOKEN", out.getvalue())

    @patch.dict("os.environ", {"SMTP_HOST": "h", "SMTP_TO": "a@example.com", "SMTP_FROM": "b@example.com", "SMTP_USER": "u", "SMTP_PASSWORD": "p"}, clear=True)
    @patch("notify.smtplib.SMTP_SSL")
    def test_smtp_sends(self, smtp):
        conn = MagicMock(); smtp.return_value.__enter__.return_value = conn
        notify("msg")
        conn.login.assert_called_once_with("u", "p"); conn.send_message.assert_called_once()

if __name__ == "__main__": unittest.main()
