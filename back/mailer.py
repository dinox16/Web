from __future__ import annotations

import atexit
import logging
import os
import queue
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Callable, Optional

from .config import env_int, env_str

logger = logging.getLogger(__name__)

APP_NAME = "Program For Student"
PURPOSE_TEXT = {"register": "đăng ký tài khoản", "reset": "đặt lại mật khẩu"}
SMTP_TIMEOUT_SECONDS = 10
PERMANENT_SMTP_ERRORS = (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)


class MailError(RuntimeError):
    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str
    console_line: str


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    username: str
    password: str
    sender: str
    implicit_ssl: bool

    @classmethod
    def from_env(cls) -> "SmtpSettings":
        username = env_str("SMTP_USERNAME")
        password = env_str("SMTP_PASSWORD")
        if not (username and password):
            raise MailError("SMTP_USERNAME/SMTP_PASSWORD chưa được cấu hình")
        port = env_int("SMTP_PORT", 587)
        return cls(
            host=env_str("SMTP_HOST", "smtp.gmail.com"),
            port=port,
            username=username,
            password=password,
            sender=env_str("MAIL_FROM", username),
            implicit_ssl=_use_implicit_ssl(port),
        )


Job = tuple[Email, SmtpSettings]


class MailQueue:
    def __init__(
        self,
        sender: Callable[[Email, SmtpSettings], None],
        max_size: int = 1000,
        max_attempts: int = 3,
        retry_delay: float = 2.0,
    ):
        self._sender = sender
        self._max_size = max_size
        self._max_attempts = max_attempts
        self._retry_delay = retry_delay
        self._lock = threading.Lock()
        self._pid: Optional[int] = None
        self._jobs: queue.Queue[Job] = queue.Queue(max_size)
        self._worker: Optional[threading.Thread] = None

    def submit(self, email: Email, settings: SmtpSettings) -> None:
        self._ensure_worker()
        try:
            self._jobs.put_nowait((email, settings))
        except queue.Full as exc:
            raise MailError("Hàng đợi email đã đầy", transient=True) from exc

    def flush(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while self._jobs.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._pid != os.getpid():
                self._pid = os.getpid()
                self._jobs = queue.Queue(self._max_size)
                self._worker = None
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="mail-queue", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        jobs = self._jobs
        while True:
            email, settings = jobs.get()
            try:
                self._deliver(email, settings)
            finally:
                jobs.task_done()

    def _deliver(self, email: Email, settings: SmtpSettings) -> None:
        for attempt in range(1, self._max_attempts + 1):
            try:
                self._sender(email, settings)
                return
            except MailError as exc:
                if not exc.transient or attempt == self._max_attempts:
                    logger.error("Bỏ email tới %s sau %d lần thử: %s", email.to, attempt, exc)
                    return
                time.sleep(self._retry_delay * 2 ** (attempt - 1))
            except Exception:
                logger.exception("Lỗi không mong đợi khi gửi email tới %s", email.to)
                return


def send_smtp(email: Email, settings: SmtpSettings) -> None:
    message = EmailMessage()
    message["Subject"] = email.subject
    message["From"] = settings.sender
    message["To"] = email.to
    message.set_content(email.text)
    message.add_alternative(email.html, subtype="html")

    context = ssl.create_default_context()
    try:
        if settings.implicit_ssl:
            with smtplib.SMTP_SSL(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS, context=context) as server:
                server.login(settings.username, settings.password)
                server.send_message(message)
        else:
            with smtplib.SMTP(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS) as server:
                server.starttls(context=context)
                server.login(settings.username, settings.password)
                server.send_message(message)
    except PERMANENT_SMTP_ERRORS as exc:
        logger.error("SMTP từ chối email tới %s: %s", email.to, exc)
        raise MailError(str(exc)) from exc
    except smtplib.SMTPResponseException as exc:
        logger.warning("SMTP trả lỗi %s khi gửi tới %s", exc.smtp_code, email.to)
        raise MailError(str(exc), transient=400 <= exc.smtp_code < 500) from exc
    except (smtplib.SMTPException, OSError) as exc:
        logger.warning("Không kết nối được SMTP khi gửi tới %s: %s", email.to, exc)
        raise MailError(str(exc), transient=True) from exc


mail_queue = MailQueue(send_smtp)
atexit.register(mail_queue.flush)


def send_otp(to_email: str, code: str, purpose: str, ttl_minutes: int) -> None:
    action = PURPOSE_TEXT.get(purpose, "xác thực tài khoản")
    text = (
        f"Xin chào,\n\n"
        f"Mã OTP để {action} của bạn là: {code}\n"
        f"Mã có hiệu lực trong {ttl_minutes} phút.\n\n"
        f"Nếu bạn không yêu cầu mã này, vui lòng bỏ qua email.\n\n"
        f"-- {APP_NAME}"
    )
    html = _layout(
        f"<p>Mã OTP để <b>{action}</b> của bạn là:</p>"
        f'<div style="font-size:28px;font-weight:700;letter-spacing:8px;background:#fff;'
        f"border:2px dashed #1976d2;color:#1250a3;padding:14px 0;text-align:center;"
        f'border-radius:10px;margin:14px 0;">{code}</div>'
        f"<p>Mã có hiệu lực trong <b>{ttl_minutes}</b> phút.</p>"
        f'<p style="color:#666;font-size:0.9rem;">Nếu bạn không yêu cầu mã này, vui lòng bỏ qua email.</p>'
    )
    _dispatch(Email(to_email, f"[{APP_NAME}] Mã OTP {action}", text, html, f"OTP {purpose} cho {to_email}: {code}"))


def send_account_exists(to_email: str) -> None:
    text = (
        f"Xin chào,\n\n"
        f"Có người vừa dùng email này để đăng ký tài khoản mới, nhưng email đã có tài khoản.\n"
        f"Nếu bạn quên mật khẩu, hãy dùng chức năng Quên mật khẩu.\n"
        f"Nếu không phải bạn, vui lòng bỏ qua email.\n\n"
        f"-- {APP_NAME}"
    )
    html = _layout(
        "<p>Có người vừa dùng email này để đăng ký tài khoản mới, nhưng email đã có tài khoản.</p>"
        "<p>Nếu bạn quên mật khẩu, hãy dùng chức năng <b>Quên mật khẩu</b>.</p>"
        '<p style="color:#666;font-size:0.9rem;">Nếu không phải bạn, vui lòng bỏ qua email.</p>'
    )
    _dispatch(Email(to_email, f"[{APP_NAME}] Email đã được đăng ký", text, html, f"Email đã tồn tại: {to_email}"))


def _dispatch(email: Email) -> None:
    if env_str("MAIL_BACKEND", "smtp").lower() == "console":
        logger.warning("[mail:console] %s", email.console_line)
        return
    settings = SmtpSettings.from_env()
    if env_str("MAIL_DELIVERY", "background").lower() == "sync":
        send_smtp(email, settings)
    else:
        mail_queue.submit(email, settings)


def _layout(body: str) -> str:
    return (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:520px;margin:auto;padding:24px;'
        'border-radius:14px;background:#f7faff;border:1px solid #e0e8f5;">'
        f'<h2 style="color:#1976d2;margin:0 0 10px 0;">{APP_NAME}</h2>'
        f"<p>Xin chào,</p>{body}"
        '<hr style="border:none;border-top:1px solid #e0e8f5;"/>'
        f'<p style="color:#888;font-size:0.85rem;margin:0;">-- {APP_NAME} --</p>'
        "</div>"
    )


def _use_implicit_ssl(port: int) -> bool:
    mode = env_str("SMTP_TLS_MODE").lower()
    if mode in ("ssl", "smtps"):
        return True
    if mode == "starttls":
        return False
    return port == 465
