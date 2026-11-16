from __future__ import annotations

import re
import secrets
from datetime import timedelta
from typing import Any, Optional

from flask import jsonify, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import mailer
from .config import env_int
from .db import Record, store, utcnow

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}")
MIN_PASSWORD_LENGTH = 8
MAX_OTP_ATTEMPTS = 5
PURPOSES = ("register", "reset")

MSG_RESET_SENT = "Nếu email đã được đăng ký, mã OTP đã được gửi tới hộp thư của bạn."
MSG_REGISTER_SENT = "Đã gửi email xác nhận. Vui lòng kiểm tra hộp thư."
MSG_OTP_INVALID = "Mã OTP không đúng. Vui lòng kiểm tra lại."
MSG_OTP_UNAVAILABLE = "Mã OTP không còn hiệu lực hoặc đã nhập sai quá nhiều lần. Vui lòng yêu cầu mã mới."
MSG_MAIL_FAILED = "Không gửi được email, vui lòng thử lại sau."

_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16))


def _ok(status: int = 200, **data: Any):
    return jsonify(ok=True, **data), status


def _err(message: str, status: int = 400):
    return jsonify(ok=False, error=message), status


def _payload() -> dict[str, Any]:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else request.form.to_dict()


def _field(data: dict[str, Any], *names: str) -> str:
    return next((str(data[name]) for name in names if data.get(name)), "")


def _email(data: dict[str, Any]) -> str:
    return _field(data, "email").strip().lower()


def _otp_length() -> int:
    return min(max(env_int("OTP_LENGTH", 6), 4), 10)


def _otp_ttl_minutes() -> int:
    return max(env_int("OTP_TTL_MINUTES", 10), 1)


def _resend_cooldown_seconds() -> int:
    return max(env_int("OTP_RESEND_COOLDOWN", 60), 0)


def _cooldown_remaining(email: str, purpose: str) -> int:
    record = store().get_otp(email, purpose)
    if not record:
        return 0
    elapsed = (utcnow() - record["created_at"]).total_seconds()
    return max(0, int(_resend_cooldown_seconds() - elapsed))


def _issue_otp(email: str, purpose: str, payload: Optional[Record] = None, account_exists: bool = False):
    code = "".join(secrets.choice("0123456789") for _ in range(_otp_length()))
    now = utcnow()
    store().save_otp({
        "email": email,
        "purpose": purpose,
        "code_hash": generate_password_hash(code),
        "payload": payload or {},
        "attempts": 0,
        "created_at": now,
        "expires_at": now + timedelta(minutes=_otp_ttl_minutes()),
    })
    try:
        if account_exists:
            mailer.send_account_exists(email)
        else:
            mailer.send_otp(email, code, purpose, _otp_ttl_minutes())
    except mailer.MailError:
        store().delete_otp(email, purpose)
        return _err(MSG_MAIL_FAILED, 503)
    return None


def _consume_otp(email: str, purpose: str, otp_raw: str) -> tuple[Optional[Record], str]:
    code = re.sub(r"\D", "", otp_raw)
    if len(code) != _otp_length():
        return None, f"Mã OTP gồm đúng {_otp_length()} chữ số."

    record = store().take_otp_attempt(email, purpose, MAX_OTP_ATTEMPTS)
    if not record or record["expires_at"] <= utcnow():
        return None, MSG_OTP_UNAVAILABLE
    if not check_password_hash(record["code_hash"], code):
        return None, MSG_OTP_INVALID
    if not store().delete_otp(email, purpose):
        return None, MSG_OTP_UNAVAILABLE
    return record, ""


def _start_reset(email: str):
    if store().find_user(email=email) and not _cooldown_remaining(email, "reset"):
        error = _issue_otp(email, "reset")
        if error:
            return error
    return _ok(message=MSG_RESET_SENT, email=email, ttl_minutes=_otp_ttl_minutes())


def validate_session() -> None:
    username = session.get("username")
    if not username:
        return
    user = store().find_user(username=username)
    if not user or user.get("password_changed_at", "") != session.get("pwd_ts", ""):
        session.clear()


def login():
    data = _payload()
    identifier = _field(data, "username").strip()
    password = _field(data, "passwd", "password")
    if not identifier or not password:
        return _err("Vui lòng nhập tên đăng nhập và mật khẩu.")

    user = store().find_user(username=identifier) or store().find_user(email=identifier.lower())
    password_hash = user.get("passwd", "") if user else _DUMMY_PASSWORD_HASH
    if not check_password_hash(password_hash, password) or not user:
        return _err("Sai tên đăng nhập hoặc mật khẩu.", 401)

    session.clear()
    session.permanent = True
    session["username"] = user["username"]
    session["email"] = user.get("email", "")
    session["pwd_ts"] = user.get("password_changed_at", "")
    return _ok(redirect=url_for("dashboard"), username=user["username"])


def register_start():
    data = _payload()
    username = _field(data, "username").strip()
    email = _email(data)
    password = _field(data, "passwd", "password")

    if not USERNAME_RE.fullmatch(username):
        return _err("Tên đăng nhập 3-32 ký tự, chỉ chứa chữ, số và . _ -")
    if not EMAIL_RE.fullmatch(email):
        return _err("Email không hợp lệ.")
    if len(password) < MIN_PASSWORD_LENGTH:
        return _err(f"Mật khẩu tối thiểu {MIN_PASSWORD_LENGTH} ký tự.")
    if store().find_user(username=username):
        return _err("Tên đăng nhập đã tồn tại.")

    remaining = _cooldown_remaining(email, "register")
    if remaining:
        return _err(f"Vui lòng đợi {remaining}s trước khi yêu cầu mã mới.", 429)

    payload = {"username": username, "passwd_hash": generate_password_hash(password)}
    error = _issue_otp(email, "register", payload, account_exists=bool(store().find_user(email=email)))
    if error:
        return error
    return _ok(message=MSG_REGISTER_SENT, email=email, ttl_minutes=_otp_ttl_minutes())


def register_verify():
    data = _payload()
    email = _email(data)
    record, error = _consume_otp(email, "register", _field(data, "otp"))
    if error:
        return _err(error)

    payload = record["payload"]
    created = store().create_user({
        "username": payload["username"],
        "email": email,
        "passwd": payload["passwd_hash"],
        "created_at": utcnow().isoformat(),
    })
    if not created:
        return _err("Tên đăng nhập hoặc email đã được sử dụng.", 409)
    return _ok(message="Đăng ký thành công! Hãy đăng nhập.", username=payload["username"])


def forgot_start():
    email = _email(_payload())
    if not EMAIL_RE.fullmatch(email):
        return _err("Email không hợp lệ.")
    return _start_reset(email)


def forgot_verify():
    data = _payload()
    email = _email(data)
    new_password = _field(data, "new_passwd", "new_password")
    if len(new_password) < MIN_PASSWORD_LENGTH:
        return _err(f"Mật khẩu mới tối thiểu {MIN_PASSWORD_LENGTH} ký tự.")

    _, error = _consume_otp(email, "reset", _field(data, "otp"))
    if error:
        return _err(error)
    if not store().update_password(email, generate_password_hash(new_password), utcnow().isoformat()):
        return _err(MSG_OTP_UNAVAILABLE)
    return _ok(message="Đặt lại mật khẩu thành công! Hãy đăng nhập.")


def otp_resend():
    data = _payload()
    email = _email(data)
    purpose = _field(data, "purpose").strip() or "register"

    if purpose not in PURPOSES:
        return _err("Loại OTP không hợp lệ.")
    if not EMAIL_RE.fullmatch(email):
        return _err("Email không hợp lệ.")
    if purpose == "reset":
        return _start_reset(email)

    record = store().get_otp(email, "register")
    if not record:
        return _err("Phiên đăng ký đã hết hạn. Vui lòng đăng ký lại.")
    remaining = _cooldown_remaining(email, "register")
    if remaining:
        return _err(f"Vui lòng đợi {remaining}s trước khi yêu cầu mã mới.", 429)

    error = _issue_otp(email, "register", record["payload"], account_exists=bool(store().find_user(email=email)))
    if error:
        return error
    return _ok(message=MSG_REGISTER_SENT, ttl_minutes=_otp_ttl_minutes())
