from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from flask import current_app
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

from .config import env_bool, env_str

Record = dict[str, Any]

logger = logging.getLogger(__name__)

DEFAULT_JSON_PATH = Path(__file__).resolve().parent.parent / "instance" / "users.json"


class ConfigurationError(RuntimeError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_index(collection, keys: list[tuple[str, int]], **options: Any) -> None:
    existing = next((i for i in collection.list_indexes() if list(i["key"].items()) == keys), None)
    if existing is None:
        try:
            collection.create_index(keys, **options)
        except OperationFailure:
            logger.exception("Không tạo được index %s trên %s", keys, collection.name)
        return
    missing = {k: v for k, v in options.items() if existing.get(k) != v}
    if missing:
        logger.warning(
            "Index %s trên %s đã tồn tại (tên %s) nhưng thiếu tuỳ chọn %s",
            keys, collection.name, existing["name"], missing,
        )


class MongoStore:
    def __init__(self, uri: str, db_name: str, users_coll: str, otp_coll: str):
        self._client = MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True)
        database = self._client[db_name]
        self._users = database[users_coll]
        self._otps = database[otp_coll]
        self._indexes_ready = False
        self._lock = threading.Lock()

    def _ensure_indexes(self) -> None:
        if self._indexes_ready:
            return
        with self._lock:
            if self._indexes_ready:
                return
            _ensure_index(self._users, [("username", 1)], unique=True)
            _ensure_index(self._users, [("email", 1)], unique=True)
            _ensure_index(self._otps, [("expires_at", 1)], expireAfterSeconds=0)
            _ensure_index(self._otps, [("email", 1), ("purpose", 1)])
            self._indexes_ready = True

    def ping(self) -> bool:
        try:
            self._client.admin.command("ping")
            return True
        except PyMongoError:
            return False

    def find_user(self, *, username: str = "", email: str = "") -> Optional[Record]:
        self._ensure_indexes()
        query = {"username": username} if username else {"email": email}
        return self._users.find_one(query, {"_id": 0})

    def create_user(self, user: Record) -> bool:
        self._ensure_indexes()
        try:
            self._users.insert_one(dict(user))
            return True
        except DuplicateKeyError:
            return False

    def update_password(self, email: str, password_hash: str, changed_at: str) -> bool:
        result = self._users.update_one(
            {"email": email},
            {"$set": {"passwd": password_hash, "password_changed_at": changed_at}},
        )
        return result.matched_count > 0

    def save_otp(self, record: Record) -> None:
        self._ensure_indexes()
        key = {"email": record["email"], "purpose": record["purpose"]}
        self._otps.replace_one(key, record, upsert=True)

    def get_otp(self, email: str, purpose: str) -> Optional[Record]:
        return self._otps.find_one({"email": email, "purpose": purpose}, {"_id": 0})

    def take_otp_attempt(self, email: str, purpose: str, max_attempts: int) -> Optional[Record]:
        record = self._otps.find_one_and_update(
            {"email": email, "purpose": purpose, "attempts": {"$lt": max_attempts}},
            {"$inc": {"attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if record:
            record.pop("_id", None)
        return record

    def delete_otp(self, email: str, purpose: str) -> bool:
        return self._otps.delete_one({"email": email, "purpose": purpose}).deleted_count > 0


class JsonStore:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._otps: dict[tuple[str, str], Record] = {}

    def ping(self) -> bool:
        return True

    def _read(self) -> list[Record]:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []

    def _write(self, users: list[Record]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        tmp_path.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, self._path)

    def find_user(self, *, username: str = "", email: str = "") -> Optional[Record]:
        field, value = ("username", username) if username else ("email", email)
        with self._lock:
            return next((dict(u) for u in self._read() if u.get(field) == value), None)

    def create_user(self, user: Record) -> bool:
        with self._lock:
            users = self._read()
            if any(u.get("username") == user["username"] or u.get("email") == user["email"] for u in users):
                return False
            users.append(dict(user))
            self._write(users)
            return True

    def update_password(self, email: str, password_hash: str, changed_at: str) -> bool:
        with self._lock:
            users = self._read()
            matched = [u for u in users if u.get("email") == email]
            for user in matched:
                user["passwd"] = password_hash
                user["password_changed_at"] = changed_at
            if matched:
                self._write(users)
            return bool(matched)

    def save_otp(self, record: Record) -> None:
        with self._lock:
            self._otps[(record["email"], record["purpose"])] = dict(record)

    def get_otp(self, email: str, purpose: str) -> Optional[Record]:
        with self._lock:
            record = self._otps.get((email, purpose))
            return dict(record) if record else None

    def take_otp_attempt(self, email: str, purpose: str, max_attempts: int) -> Optional[Record]:
        with self._lock:
            record = self._otps.get((email, purpose))
            if not record or record["attempts"] >= max_attempts:
                return None
            record["attempts"] += 1
            return dict(record)

    def delete_otp(self, email: str, purpose: str) -> bool:
        with self._lock:
            return self._otps.pop((email, purpose), None) is not None


Store = MongoStore | JsonStore


def create_store() -> Store:
    uri = env_str("MONGODB_URI")
    if uri:
        return MongoStore(
            uri,
            env_str("MONGODB_DB", "pfs_db"),
            env_str("MONGODB_USERS_COLL", "users"),
            env_str("MONGODB_OTP_COLL", "otp_codes"),
        )
    if env_bool("USE_JSON_STORE"):
        return JsonStore(Path(env_str("USER_JSON_PATH") or DEFAULT_JSON_PATH))
    raise ConfigurationError(
        "Chưa cấu hình nơi lưu dữ liệu: đặt MONGODB_URI, hoặc USE_JSON_STORE=1 khi phát triển local."
    )


def store() -> Store:
    return current_app.extensions["store"]
