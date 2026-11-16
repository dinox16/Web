import unittest
from datetime import timedelta
from unittest import mock

try:
    import mongomock
except ImportError:
    mongomock = None

from back.db import MongoStore, utcnow
from tests import test_app


def _mongo_store() -> MongoStore:
    with mock.patch("back.db.MongoClient", mongomock.MongoClient):
        return MongoStore("mongodb://test", "Cluster0", "users", "otp_codes")


@unittest.skipUnless(mongomock, "cần cài mongomock")
class TestMongoStore(unittest.TestCase):
    def setUp(self):
        self.store = _mongo_store()

    def test_users(self):
        self.assertTrue(self.store.create_user({"username": "a", "email": "a@x.com", "passwd": "h"}))
        self.assertFalse(self.store.create_user({"username": "a", "email": "b@x.com", "passwd": "h"}))
        self.assertNotIn("_id", self.store.find_user(email="a@x.com"))
        self.assertTrue(self.store.update_password("a@x.com", "h2", "t"))
        self.assertEqual(self.store.find_user(username="a")["password_changed_at"], "t")
        self.assertFalse(self.store.update_password("nobody@x.com", "h", "t"))

    def test_otp_lifecycle(self):
        now = utcnow()
        record = {"email": "a@x.com", "purpose": "reset", "attempts": 0, "created_at": now,
                  "expires_at": now + timedelta(minutes=5), "code_hash": "c", "payload": {}}
        self.store.save_otp(record)
        self.store.save_otp(dict(record, code_hash="c2"))
        self.assertEqual(self.store.get_otp("a@x.com", "reset")["code_hash"], "c2")
        attempts = [self.store.take_otp_attempt("a@x.com", "reset", 5) for _ in range(6)]
        self.assertEqual([a["attempts"] if a else None for a in attempts], [1, 2, 3, 4, 5, None])
        self.assertTrue(self.store.delete_otp("a@x.com", "reset"))
        self.assertFalse(self.store.delete_otp("a@x.com", "reset"))


@unittest.skipUnless(mongomock, "cần cài mongomock")
class TestAuthOnMongo(test_app.TestAuth):
    def setUp(self):
        super().setUp()
        self.store = _mongo_store()
        test_app.app_module.app.extensions["store"] = self.store

    def test_otp_attempts_are_atomic(self):
        self.skipTest("Tính nguyên tử do MongoDB đảm bảo, mongomock không mô phỏng được.")


if __name__ == "__main__":
    unittest.main()
