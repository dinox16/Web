import json
import os
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP_DIR = Path(tempfile.mkdtemp())
QUIZ_DIR = TMP_DIR / "quizzes"
QUIZ_DIR.mkdir()
(QUIZ_DIR / "is385.json").write_text(json.dumps([
    {"id": 1, "q": "Q1", "opts": {"A": "a", "B": "b"}, "ans": "B", "type": "mcq"},
    {"id": 2, "q": "Q2", "opts": {"A": "a", "B": "b"}, "ans": "A", "type": "mcq"},
]), encoding="utf-8")

os.environ.update({
    "SECRET_KEY": "x" * 64,
    "MONGODB_URI": "",
    "USE_JSON_STORE": "1",
    "MAIL_BACKEND": "console",
    "QUIZ_DATA_DIR": str(QUIZ_DIR),
    "SESSION_COOKIE_SECURE": "false",
    "OTP_RESEND_COOLDOWN": "60",
})

import app as app_module
from back import mailer
from back.db import JsonStore, utcnow

PASSWORD = "matkhau123"


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.store = JsonStore(Path(tempfile.mkdtemp(dir=TMP_DIR)) / "users.json")
        app_module.app.extensions["store"] = self.store
        app_module.limiter.reset()
        self.client = app_module.app.test_client()
        self.sent_codes = []
        patcher = mock.patch.object(mailer, "send_otp", side_effect=lambda to, code, purpose, ttl: self.sent_codes.append(code))
        self.account_exists_mail = mock.patch.object(mailer, "send_account_exists").start()
        patcher.start()
        self.addCleanup(mock.patch.stopall)

    def post(self, path, client=None, **payload):
        return (client or self.client).post(path, json=payload)

    def register(self, username="alice", email="alice@example.com"):
        self.assertEqual(self.post("/api/register/start", username=username, email=email, passwd=PASSWORD).status_code, 200)
        response = self.post("/api/register/verify", email=email, otp=self.sent_codes[-1])
        self.assertEqual(response.status_code, 200, response.get_json())

    def login(self, client=None, username="alice", password=PASSWORD):
        return self.post("/api/login", client=client, username=username, passwd=password)


class TestConfig(unittest.TestCase):
    def test_placeholder_secret_rejected(self):
        for value in ("please-change-me-to-a-random-secret", "short"):
            with mock.patch.dict(os.environ, {"SECRET_KEY": value}), self.assertRaises(RuntimeError):
                app_module._secret_key()


class TestAuth(AppTestCase):
    def test_register_and_login(self):
        self.register()
        user = self.store.find_user(username="alice")
        self.assertNotEqual(user["passwd"], PASSWORD)
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["username"], "alice")

    def test_login_by_email_and_wrong_password(self):
        self.register()
        self.assertEqual(self.login(username="ALICE@example.com").status_code, 200)
        self.assertEqual(self.login(password="sai-mat-khau").status_code, 401)
        self.assertEqual(self.login(username="khong-ton-tai").get_json()["error"], "Sai tên đăng nhập hoặc mật khẩu.")

    def test_pending_password_hash_not_in_cookie(self):
        self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
        with self.client.session_transaction() as session:
            self.assertNotIn("pending_register", session)

    def test_otp_locked_after_five_wrong_attempts(self):
        self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
        code = self.sent_codes[-1]
        wrong = str((int(code) + 1) % 10**len(code)).zfill(len(code))
        for _ in range(5):
            self.assertIn("không đúng", self.post("/api/register/verify", email="alice@example.com", otp=wrong).get_json()["error"])
        response = self.post("/api/register/verify", email="alice@example.com", otp=code)
        self.assertIn("không còn hiệu lực", response.get_json()["error"])
        self.assertIsNone(self.store.find_user(username="alice"))

    def test_otp_attempts_are_atomic(self):
        self.store.save_otp({"email": "e", "purpose": "register", "attempts": 0})
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.store.take_otp_attempt("e", "register", 5))) for _ in range(50)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(r is not None for r in results), 5)

    def test_expired_otp_rejected(self):
        self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
        record = self.store.get_otp("alice@example.com", "register")
        record["expires_at"] = utcnow() - timedelta(seconds=1)
        self.store.save_otp(record)
        response = self.post("/api/register/verify", email="alice@example.com", otp=self.sent_codes[-1])
        self.assertEqual(response.status_code, 400)

    def test_resend_cooldown(self):
        self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
        response = self.post("/api/otp/resend", email="alice@example.com", purpose="register")
        self.assertEqual(response.status_code, 429)
        with mock.patch.dict(os.environ, {"OTP_RESEND_COOLDOWN": "0"}):
            response = self.post("/api/otp/resend", email="alice@example.com", purpose="register")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.sent_codes), 2)
        self.assertEqual(self.post("/api/register/verify", email="alice@example.com", otp=self.sent_codes[-1]).status_code, 200)

    def test_register_existing_email_does_not_leak(self):
        self.register()
        response = self.post("/api/register/start", username="bob", email="alice@example.com", passwd=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.account_exists_mail.assert_called_once_with("alice@example.com")
        self.assertEqual(len(self.sent_codes), 1)

    def test_forgot_password_does_not_leak(self):
        self.register()
        known = self.post("/api/forgot/start", email="alice@example.com").get_json()
        unknown = self.post("/api/forgot/start", email="nobody@example.com").get_json()
        self.assertEqual(known["message"], unknown["message"])
        self.assertEqual(len(self.sent_codes), 2)

    def test_password_reset_logs_out_other_sessions(self):
        self.register()
        other = app_module.app.test_client()
        self.login(client=other)
        self.assertEqual(other.get("/api/quiz/is385/questions").status_code, 200)

        self.post("/api/forgot/start", email="alice@example.com")
        response = self.post("/api/forgot/verify", email="alice@example.com", otp=self.sent_codes[-1], new_passwd="moi-123456")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(other.get("/api/quiz/is385/questions").status_code, 401)
        self.assertEqual(self.login(password=PASSWORD).status_code, 401)
        self.assertEqual(self.login(password="moi-123456").status_code, 200)

    def test_mail_failure_returns_generic_error(self):
        with mock.patch.object(mailer, "send_otp", side_effect=mailer.MailError("smtp auth failed for user x")):
            response = self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("smtp", response.get_json()["error"].lower())
        self.assertIsNone(self.store.get_otp("alice@example.com", "register"))

    def test_register_with_background_mail_queue(self):
        delivered = []
        queue = mailer.MailQueue(lambda email, settings: delivered.append(email))
        env = {"MAIL_BACKEND": "smtp", "MAIL_DELIVERY": "background", "SMTP_USERNAME": "u@gmail.com", "SMTP_PASSWORD": "p"}
        mock.patch.stopall()
        with mock.patch.dict(os.environ, env), mock.patch.object(mailer, "mail_queue", queue):
            response = self.post("/api/register/start", username="alice", email="alice@example.com", passwd=PASSWORD)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(queue.flush(2))
        code = delivered[0].console_line.rsplit(": ", 1)[1]
        self.assertIn(code, delivered[0].text)
        self.assertEqual(self.post("/api/register/verify", email="alice@example.com", otp=code).status_code, 200)

    def test_login_rate_limited(self):
        statuses = [self.login(password="sai").status_code for _ in range(11)]
        self.assertEqual(statuses[-1], 429)
        self.assertFalse(self.login(password="sai").get_json()["ok"])

    def test_validation_errors(self):
        self.assertEqual(self.post("/api/register/start", username="a", email="x@y.com", passwd=PASSWORD).status_code, 400)
        self.assertEqual(self.post("/api/register/start", username="alice", email="bad", passwd=PASSWORD).status_code, 400)
        self.assertEqual(self.post("/api/register/start", username="alice", email="x@y.com", passwd="123").status_code, 400)


class TestQuizRoutes(AppTestCase):
    def setUp(self):
        super().setUp()
        self.register()
        self.login()

    def test_requires_login(self):
        anonymous = app_module.app.test_client()
        self.assertEqual(anonymous.get("/api/quiz/is385/questions").status_code, 401)
        self.assertEqual(anonymous.post("/submit/is385", json={}).status_code, 401)

    def test_questions_hide_answers(self):
        response = self.client.get("/api/quiz/is385/questions")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(all("ans" not in q for q in response.get_json()))

    def test_submit(self):
        result = self.client.post("/submit/is385", json={"1": "B", "2": "B"}).get_json()
        self.assertEqual((result["correct"], result["total"], result["score"]), (1, 2, 50))

    def test_check_answer(self):
        correct = self.client.post("/api/quiz/is385/check", json={"id": 1, "answer": "B"}).get_json()
        self.assertEqual((correct["correct"], correct["answer"]), (True, ["B"]))
        wrong = self.client.post("/api/quiz/is385/check", json={"id": "2", "answer": "B"}).get_json()
        self.assertEqual((wrong["correct"], wrong["answer"]), (False, ["A"]))

    def test_check_answer_errors(self):
        self.assertEqual(self.client.post("/api/quiz/is385/check", json={"id": 99, "answer": "A"}).status_code, 404)
        self.assertEqual(self.client.post("/api/quiz/is385/check", json=["A"]).status_code, 400)
        self.assertEqual(app_module.app.test_client().post("/api/quiz/is385/check", json={"id": 1}).status_code, 401)

    def test_quiz_page_exposes_check_url(self):
        html = self.client.get("/quiz/is385").get_data(as_text=True)
        self.assertIn('"/api/quiz/is385/check"', html)
        self.assertIn('"/api/quiz/is385/questions"', html)

    def test_submit_invalid_payload(self):
        self.assertEqual(self.client.post("/submit/is385", json=5).status_code, 400)
        self.assertEqual(self.client.post("/submit/is385", data="x").status_code, 400)

    def test_unknown_subject(self):
        self.assertEqual(self.client.get("/api/quiz/khong-co/questions").status_code, 404)
        self.assertEqual(self.client.get("/api/quiz/mth254/questions").get_json()["ok"], False)

    def test_static_answers_not_served(self):
        self.assertEqual(self.client.get("/static/data/is385.json").status_code, 404)

    def test_no_store_header(self):
        self.assertEqual(self.client.get("/api/quiz/is385/questions").headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
