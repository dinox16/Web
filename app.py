from __future__ import annotations

from datetime import timedelta
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from pymongo.errors import PyMongoError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from back import auth, quiz
from back.config import env_bool, env_int, env_str
from back.db import create_store, store
from back.subjects import SUBJECTS, get_subject

PROJECT_ROOT = Path(__file__).resolve().parent
AUTH_TABS = ("signin", "signup", "forgot")
JSON_PATH_PREFIXES = ("/api/", "/submit/", "/login", "/register")

LOGIN_LIMIT = "10 per minute;50 per hour"
OTP_SEND_LIMIT = "5 per minute;20 per hour"
OTP_VERIFY_LIMIT = "10 per minute;60 per hour"
SUBMIT_LIMIT = "30 per minute"
CHECK_LIMIT = "120 per minute"
CHATBOT_LIMIT = "20 per minute"

DEBUG = env_bool("FLASK_DEBUG")


def _secret_key() -> str:
    key = env_str("SECRET_KEY")
    if len(key) < 32 or "change-me" in key:
        raise RuntimeError(
            "SECRET_KEY phải là chuỗi ngẫu nhiên dài ít nhất 32 ký tự. "
            'Tạo bằng: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    return key


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=env_bool("SESSION_COOKIE_SECURE", not DEBUG),
    PERMANENT_SESSION_LIFETIME=timedelta(days=env_int("SESSION_LIFETIME_DAYS", 7)),
    QUIZ_DATA_DIR=Path(env_str("QUIZ_DATA_DIR") or PROJECT_ROOT / "data" / "quizzes"),
)
if env_bool("TRUST_PROXY"):
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.extensions["store"] = create_store()

limiter = Limiter(
    get_remote_address,
    app=app,
    storage_uri=env_str("RATELIMIT_STORAGE_URI", "memory://"),
    headers_enabled=True,
    enabled=env_bool("RATELIMIT_ENABLED", True),
)


def _wants_json() -> bool:
    return request.path.startswith(JSON_PATH_PREFIXES) or request.is_json


def _json_error(message: str, status: int):
    return jsonify(ok=False, error=message), status


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if "username" not in session:
            if _wants_json():
                return _json_error("Bạn cần đăng nhập.", 401)
            return redirect(url_for("intro"))
        return view(*args, **kwargs)
    return wrapper


def guest_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if "username" in session:
            return redirect(url_for("dashboard"))
        return view(*args, **kwargs)
    return wrapper


def _subject_or_404(slug: str) -> dict:
    subject = get_subject(slug)
    if not subject:
        abort(404)
    return subject


def _questions_or_404(slug: str) -> list[dict]:
    _subject_or_404(slug)
    try:
        return quiz.load_questions(app.config["QUIZ_DATA_DIR"], slug)
    except quiz.QuizNotFound:
        abort(404)


@app.before_request
def validate_session():
    if request.endpoint != "static":
        auth.validate_session()


@app.after_request
def disable_page_cache(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def inject_globals():
    return {"current_user": session.get("username"), "current_email": session.get("email")}


@app.get("/")
def home():
    return redirect(url_for("dashboard" if "username" in session else "intro"))


@app.get("/intro")
@guest_only
def intro():
    return render_template("intro.html", subject_count=len(SUBJECTS))


@app.get("/auth", endpoint="auth")
@guest_only
def auth_page():
    tab = request.args.get("tab", "signin")
    return render_template(
        "auth.html",
        initial_tab=tab if tab in AUTH_TABS else "signin",
        subjects_count=len(SUBJECTS),
    )


@app.get("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html", subjects=SUBJECTS)


@app.get("/logout")
def logout_route():
    session.clear()
    return redirect(url_for("intro"))


@app.get("/subject/<subject_slug>")
@login_required
def subject_detail_route(subject_slug):
    return redirect(url_for("quiz_dashboard", subject_slug=subject_slug))


@app.get("/quiz/<subject_slug>")
@login_required
def quiz_dashboard(subject_slug):
    subject = _subject_or_404(subject_slug)
    return render_template(
        "quiz-form.html",
        subject_name=subject["name"],
        subject_slug=subject_slug,
        subject_icon=subject.get("icon", "fa-solid fa-book"),
        json_url=url_for("quiz_questions", subject_slug=subject_slug),
        check_url=url_for("check_quiz_answer", subject_slug=subject_slug),
        submit_url=url_for("submit_quiz", subject_slug=subject_slug),
    )


@app.get("/chatbot")
@app.get("/chatbot/<subject_slug>")
@login_required
def chatbot_page(subject_slug=None):
    return render_template("chatbot.html", subjects=SUBJECTS, current_subject=get_subject(subject_slug))


@app.get("/api/quiz/<subject_slug>/questions")
@login_required
def quiz_questions(subject_slug):
    return jsonify(quiz.public_questions(_questions_or_404(subject_slug)))


@app.post("/api/quiz/<subject_slug>/check")
@limiter.limit(CHECK_LIMIT)
@login_required
def check_quiz_answer(subject_slug):
    questions = _questions_or_404(subject_slug)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("Dữ liệu không hợp lệ.", 400)
    question = quiz.find_question(questions, data.get("id"))
    if question is None:
        return _json_error("Không tìm thấy câu hỏi.", 404)
    return jsonify(quiz.check_answer(question, data.get("answer")))


@app.post("/submit/<subject_slug>")
@limiter.limit(SUBMIT_LIMIT)
@login_required
def submit_quiz(subject_slug):
    questions = _questions_or_404(subject_slug)
    try:
        answers = quiz.parse_submission(request.get_json(silent=True), questions)
    except quiz.InvalidSubmission as exc:
        return _json_error(str(exc), 400)
    return jsonify(quiz.grade(questions, answers))


@app.post("/api/login")
@app.post("/login", endpoint="login_legacy")
@limiter.limit(LOGIN_LIMIT)
def api_login():
    return auth.login()


@app.post("/api/register/start")
@app.post("/register", endpoint="register_legacy")
@limiter.limit(OTP_SEND_LIMIT)
def api_register_start():
    return auth.register_start()


@app.post("/api/register/verify")
@limiter.limit(OTP_VERIFY_LIMIT)
def api_register_verify():
    return auth.register_verify()


@app.post("/api/forgot/start")
@limiter.limit(OTP_SEND_LIMIT)
def api_forgot_start():
    return auth.forgot_start()


@app.post("/api/forgot/verify")
@limiter.limit(OTP_VERIFY_LIMIT)
def api_forgot_verify():
    return auth.forgot_verify()


@app.post("/api/otp/resend")
@limiter.limit(OTP_SEND_LIMIT)
def api_otp_resend():
    return auth.otp_resend()


@app.post("/api/chatbot/ask")
@limiter.limit(CHATBOT_LIMIT)
@login_required
def api_chatbot_ask():
    data = request.get_json(silent=True)
    question = str(data.get("question") or "")[:200] if isinstance(data, dict) else ""
    return jsonify(
        ok=True,
        answer=f"[Stub] Tính năng AI sẽ được kích hoạt sau khi cấu hình backend. Câu hỏi của bạn đã được nhận: {question}",
        sources=[],
    )


@app.get("/api/health")
@limiter.exempt
def api_health():
    healthy = store().ping()
    return jsonify(ok=healthy), 200 if healthy else 503


@app.errorhandler(HTTPException)
def handle_http_error(error: HTTPException):
    if not _wants_json():
        return error
    messages = {
        404: "Không tìm thấy tài nguyên.",
        405: "Phương thức không được hỗ trợ.",
        429: "Bạn thao tác quá nhanh, vui lòng thử lại sau.",
    }
    return _json_error(messages.get(error.code, error.description or "Lỗi yêu cầu."), error.code or 500)


@app.errorhandler(PyMongoError)
def handle_database_error(error: PyMongoError):
    app.logger.exception("Lỗi cơ sở dữ liệu")
    message = "Hệ thống dữ liệu đang gặp sự cố, vui lòng thử lại sau."
    return _json_error(message, 503) if _wants_json() else (message, 503)


if __name__ == "__main__":
    app.run(debug=DEBUG, port=env_int("PORT", 5000))
