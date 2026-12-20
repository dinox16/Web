from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

OPTION_KEYS = ("A", "B", "C", "D")
PRIVATE_FIELDS = frozenset({"ans", "answer", "a", "keywords", "keyword", "note"})
KEYWORD_PASS_RATIO = 0.8

Question = dict[str, Any]


class QuizNotFound(LookupError):
    pass


class InvalidSubmission(ValueError):
    pass


def load_questions(directory: Path, slug: str) -> list[Question]:
    path = Path(directory) / f"{slug}.json"
    try:
        modified = path.stat().st_mtime_ns
    except FileNotFoundError as exc:
        raise QuizNotFound(slug) from exc
    return _read_questions(str(path), modified)


@lru_cache(maxsize=64)
def _read_questions(path: str, modified: int) -> list[Question]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def public_questions(questions: Iterable[Question]) -> list[Question]:
    return [_public(q) for q in questions]


def _public(question: Question) -> Question:
    public = {k: v for k, v in question.items() if k not in PRIVATE_FIELDS}
    if question.get("type", "mcq") == "mcq":
        public["multi"] = len(answer_set(expected_answer(question))) > 1
    return public


def expected_answer(question: Question) -> Any:
    return question.get("ans", question.get("answer", question.get("a")))


def options(question: Question) -> dict[str, Any]:
    opts = question.get("opts", question.get("op"))
    return opts if isinstance(opts, dict) else {}


def find_question(questions: Iterable[Question], question_id: Any) -> Optional[Question]:
    key = str(question_id)
    return next((q for q in questions if str(q.get("id")) == key), None)


def parse_submission(payload: Any, questions: list[Question]) -> list[Any]:
    if isinstance(payload, dict):
        return [payload.get(str(q.get("id")), "") for q in questions]
    if isinstance(payload, list):
        return [payload[i] if i < len(payload) else "" for i in range(len(questions))]
    raise InvalidSubmission("Dữ liệu bài làm không hợp lệ.")


def answer_set(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value]
    else:
        text = str(value).strip().upper()
        items = list(text) if re.fullmatch(r"[A-H]{2,}", text) else re.split(r"[,\s]+", text)
    return frozenset(item.strip().upper() for item in items if item.strip())


def normalize_text(text: Any) -> str:
    decomposed = unicodedata.normalize("NFD", str(text or "")).replace("đ", "d").replace("Đ", "D")
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\W+", " ", stripped.lower()).strip()


def _keywords(question: Question) -> list[str]:
    raw = question.get("keywords") or question.get("keyword") or []
    return [str(k) for k in raw if normalize_text(k)]


def _keywords_match(answer: Any, keywords: list[str]) -> bool:
    padded = f" {normalize_text(answer)} "
    hits = sum(1 for kw in keywords if f" {normalize_text(kw)} " in padded)
    return hits / len(keywords) >= KEYWORD_PASS_RATIO


def _evaluate(question: Question, given: Any) -> tuple[Optional[bool], list[str]]:
    qtype = question.get("type", "mcq")
    if qtype == "mcq":
        expected = answer_set(expected_answer(question))
        if not expected:
            return None, []
        return answer_set(given) == expected, sorted(expected)
    if qtype == "short":
        keywords = _keywords(question)
        if not keywords:
            return None, []
        return _keywords_match(given, keywords), keywords
    return None, []


def check_answer(question: Question, given: Any) -> dict[str, Any]:
    correct, expected = _evaluate(question, given)
    return {
        "id": question.get("id"),
        "question": question.get("q", question.get("question", "")),
        "user_answer": given,
        "answer": expected,
        "expected": ", ".join(expected) or "---",
        "correct": bool(correct),
        "graded": correct is not None,
        "note": question.get("note", ""),
    }


def grade(questions: list[Question], answers: list[Any]) -> dict[str, Any]:
    details = [check_answer(question, given) for question, given in zip(questions, answers)]

    graded = [d for d in details if d["graded"]]
    correct_count = sum(1 for d in graded if d["correct"])
    total = len(graded)
    return {
        "score": round(correct_count / total * 100) if total else 0,
        "correct": correct_count,
        "total": total,
        "ungraded": len(details) - total,
        "details": details,
    }


def validate_questions(questions: Any) -> list[str]:
    if not isinstance(questions, list):
        return ["File phải là một danh sách câu hỏi."]

    issues: list[str] = []
    seen_ids: set[str] = set()
    seen_texts: dict[str, Any] = {}
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            issues.append(f"Mục {index}: không phải object.")
            continue
        qid = question.get("id")
        label = f"Câu {qid}"
        if not re.fullmatch(r"\d+", str(qid)) or str(qid) in seen_ids:
            issues.append(f"{label}: id phải là số và không trùng.")
        seen_ids.add(str(qid))

        text = str(question.get("q", "")).strip()
        if not text:
            issues.append(f"{label}: thiếu nội dung câu hỏi.")
        fingerprint = _fingerprint(question)
        if fingerprint in seen_texts:
            issues.append(f"{label}: trùng với câu {seen_texts[fingerprint]}.")
        seen_texts.setdefault(fingerprint, qid)

        qtype = question.get("type", "mcq")
        if qtype == "mcq":
            issues.extend(f"{label}: {problem}" for problem in _mcq_problems(question))
        elif qtype == "short":
            if not _keywords(question):
                issues.append(f"{label}: câu tự luận thiếu keywords.")
        else:
            issues.append(f"{label}: type '{qtype}' không được hỗ trợ.")
    return issues


def _fingerprint(question: Question) -> str:
    choices = sorted(normalize_text(v) for v in options(question).values() if normalize_text(v))
    return "|".join([normalize_text(question.get("q", "")), *choices])


def _mcq_problems(question: Question) -> list[str]:
    opts = options(question)
    if not opts:
        return ["thiếu opts."]

    problems = []
    filled = {k: str(opts.get(k, "")).strip() for k in OPTION_KEYS if str(opts.get(k, "")).strip()}
    if len(filled) < 2:
        problems.append("cần ít nhất 2 lựa chọn.")
    if len(set(filled.values())) != len(filled):
        problems.append("có lựa chọn trùng nhau.")
    if any(re.search(r"\*\(|#{2,}|-{3,}", value) for value in filled.values()):
        problems.append("lựa chọn còn sót ghi chú hoặc markdown.")

    expected = answer_set(expected_answer(question))
    if not expected:
        problems.append("chưa có đáp án.")
    elif not expected <= filled.keys():
        problems.append(f"đáp án {', '.join(sorted(expected))} không nằm trong các lựa chọn.")
    return problems
