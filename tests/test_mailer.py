import os
import smtplib
import threading
import time
import unittest
from unittest import mock

from back import mailer
from back.mailer import Email, MailError, MailQueue, SmtpSettings

EMAIL = Email("a@x.com", "Tiêu đề", "nội dung", "<p>nội dung</p>", "log")
SETTINGS = SmtpSettings("smtp.test", 587, "user", "pass", "user", False)
SMTP_ENV = {
    "MAIL_BACKEND": "smtp",
    "SMTP_USERNAME": "user@gmail.com",
    "SMTP_PASSWORD": "app-password",
    "SMTP_PORT": "587",
}


class RecordingSender:
    def __init__(self, failures=()):
        self.failures = list(failures)
        self.calls = []

    def __call__(self, email, settings):
        self.calls.append(email.to)
        if self.failures:
            raise self.failures.pop(0)


class TestMailQueue(unittest.TestCase):
    def test_delivers_in_background(self):
        sender = RecordingSender()
        q = MailQueue(sender)
        q.submit(EMAIL, SETTINGS)
        self.assertTrue(q.flush(2))
        self.assertEqual(sender.calls, ["a@x.com"])

    def test_retries_transient_errors(self):
        sender = RecordingSender([MailError("tạm thời", transient=True), MailError("tạm thời", transient=True)])
        q = MailQueue(sender, retry_delay=0.001)
        q.submit(EMAIL, SETTINGS)
        self.assertTrue(q.flush(2))
        self.assertEqual(len(sender.calls), 3)

    def test_stops_after_max_attempts(self):
        sender = RecordingSender([MailError("tạm thời", transient=True)] * 5)
        q = MailQueue(sender, max_attempts=3, retry_delay=0.001)
        with self.assertLogs("back.mailer", "ERROR"):
            q.submit(EMAIL, SETTINGS)
            self.assertTrue(q.flush(2))
        self.assertEqual(len(sender.calls), 3)

    def test_does_not_retry_permanent_errors(self):
        sender = RecordingSender([MailError("sai mật khẩu")])
        q = MailQueue(sender, retry_delay=0.001)
        with self.assertLogs("back.mailer", "ERROR"):
            q.submit(EMAIL, SETTINGS)
            self.assertTrue(q.flush(2))
        self.assertEqual(len(sender.calls), 1)

    def test_worker_survives_unexpected_errors(self):
        sender = RecordingSender([ValueError("bug")])
        q = MailQueue(sender)
        with self.assertLogs("back.mailer", "ERROR"):
            q.submit(EMAIL, SETTINGS)
            q.submit(EMAIL, SETTINGS)
            self.assertTrue(q.flush(2))
        self.assertEqual(len(sender.calls), 2)

    def test_full_queue_raises(self):
        release = threading.Event()
        q = MailQueue(lambda email, settings: release.wait(2), max_size=1)
        q.submit(EMAIL, SETTINGS)
        time.sleep(0.05)
        q.submit(EMAIL, SETTINGS)
        with self.assertRaises(MailError):
            q.submit(EMAIL, SETTINGS)
        release.set()
        self.assertTrue(q.flush(2))

    def test_restarts_worker_after_fork(self):
        sender = RecordingSender()
        q = MailQueue(sender)
        q.submit(EMAIL, SETTINGS)
        q.flush(2)
        with mock.patch("back.mailer.os.getpid", return_value=-1):
            q.submit(EMAIL, SETTINGS)
            self.assertTrue(q.flush(2))
        self.assertEqual(len(sender.calls), 2)


class TestSendSmtp(unittest.TestCase):
    def _smtp_raising(self, error):
        server = mock.MagicMock()
        server.__enter__.return_value = server
        server.login.side_effect = error
        return mock.patch("back.mailer.smtplib.SMTP", return_value=server)

    def test_success_uses_starttls(self):
        server = mock.MagicMock()
        server.__enter__.return_value = server
        with mock.patch("back.mailer.smtplib.SMTP", return_value=server):
            mailer.send_smtp(EMAIL, SETTINGS)
        server.starttls.assert_called_once()
        self.assertEqual(server.send_message.call_args.args[0]["To"], "a@x.com")

    def test_authentication_error_is_permanent(self):
        with self._smtp_raising(smtplib.SMTPAuthenticationError(535, b"bad")), self.assertLogs("back.mailer"):
            with self.assertRaises(MailError) as ctx:
                mailer.send_smtp(EMAIL, SETTINGS)
        self.assertFalse(ctx.exception.transient)

    def test_4xx_is_transient_5xx_is_not(self):
        for code, transient in ((421, True), (554, False)):
            with self._smtp_raising(smtplib.SMTPResponseException(code, b"x")), self.assertLogs("back.mailer"):
                with self.assertRaises(MailError) as ctx:
                    mailer.send_smtp(EMAIL, SETTINGS)
            self.assertEqual(ctx.exception.transient, transient)

    def test_connection_error_is_transient(self):
        with mock.patch("back.mailer.smtplib.SMTP", side_effect=ConnectionRefusedError()), self.assertLogs("back.mailer"):
            with self.assertRaises(MailError) as ctx:
                mailer.send_smtp(EMAIL, SETTINGS)
        self.assertTrue(ctx.exception.transient)

    def test_port_465_uses_ssl(self):
        with mock.patch.dict(os.environ, dict(SMTP_ENV, SMTP_PORT="465")):
            self.assertTrue(SmtpSettings.from_env().implicit_ssl)


class TestDispatch(unittest.TestCase):
    def test_background_returns_before_smtp_finishes(self):
        release = threading.Event()
        sent = []
        q = MailQueue(lambda email, settings: (release.wait(2), sent.append(email.to)))
        with mock.patch.dict(os.environ, dict(SMTP_ENV, MAIL_DELIVERY="background")), mock.patch.object(mailer, "mail_queue", q):
            started = time.monotonic()
            mailer.send_otp("b@x.com", "123456", "register", 10)
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertEqual(sent, [])
            release.set()
            self.assertTrue(q.flush(2))
        self.assertEqual(sent, ["b@x.com"])

    def test_sync_mode_sends_inline(self):
        with mock.patch.dict(os.environ, dict(SMTP_ENV, MAIL_DELIVERY="sync")), mock.patch.object(mailer, "send_smtp") as send:
            mailer.send_account_exists("c@x.com")
        self.assertEqual(send.call_args.args[0].to, "c@x.com")

    def test_missing_smtp_config_fails_fast(self):
        env = dict(SMTP_ENV, SMTP_PASSWORD="")
        with mock.patch.dict(os.environ, env), mock.patch.object(mailer, "mail_queue") as q:
            with self.assertRaises(MailError):
                mailer.send_otp("d@x.com", "123456", "reset", 10)
        q.submit.assert_not_called()

    def test_console_backend_logs_code(self):
        with mock.patch.dict(os.environ, {"MAIL_BACKEND": "console"}), self.assertLogs("back.mailer", "WARNING") as logs:
            mailer.send_otp("e@x.com", "654321", "register", 10)
        self.assertIn("654321", logs.output[0])


if __name__ == "__main__":
    unittest.main()
