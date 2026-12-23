from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path, PurePath
from typing import Any, Iterable, Optional

from back.quiz import answer_set, expected_answer, normalize_text, options, validate_questions
from back.subjects import get_subject
from back.tools import clean_question_text, docx_to_quiz, split_note

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "quizzes"
DEFAULT_INBOX = PROJECT_ROOT / "data" / "incoming"
DONE_DIR_NAME = "_done"
INPUT_SUFFIXES = {".docx", ".json"}
DEFAULT_IMAGE_DIR = "static/pic"
DEFAULT_THRESHOLD = 0.9

NEW = "mới"
NEAR = "gần giống"
DUPLICATE = "trùng"
CONFLICT = "xung đột đáp án"
FILLED = "bổ sung đáp án"

Question = dict[str, Any]


@dataclass
class Decision:
    status: str
    question: Question
    match: Optional[Question] = None
    similarity: float = 1.0


@dataclass
class ImportReport:
    target: Path
    created: bool
    decisions: list[Decision] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def by_status(self, status: str) -> list[Decision]:
        return [d for d in self.decisions if d.status == status]

    @property
    def added(self) -> list[Decision]:
        return [d for d in self.decisions if d.status in (NEW, NEAR)]


def fingerprint(question: Question) -> str:
    choices = sorted(normalize_text(v) for v in options(question).values() if normalize_text(v))
    return "|".join([normalize_text(question.get("q", "")), *choices])


def similarity(a: str, b: str, floor: float = 0.0) -> float:
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < floor or matcher.quick_ratio() < floor:
        return 0.0
    return matcher.ratio()


def classify(existing: list[Question], incoming: Iterable[Question], threshold: float) -> list[Decision]:
    pool = [(fingerprint(q), q) for q in existing]
    decisions = []
    for question in incoming:
        key = fingerprint(question)
        exact = next((q for k, q in pool if k == key), None)
        if exact is not None:
            decisions.append(_compare_answers(question, exact))
            continue
        score, closest = max(((similarity(key, k, threshold), q) for k, q in pool), default=(0.0, None), key=lambda x: x[0])
        if score >= threshold:
            decisions.append(Decision(NEAR, question, closest, score))
        else:
            decisions.append(Decision(NEW, question, closest if score else None, score))
        pool.append((key, question))
    return decisions


def answer_texts(question: Question) -> frozenset[str]:
    opts = {str(k).upper(): v for k, v in options(question).items()}
    letters = answer_set(expected_answer(question))
    if not opts:
        return letters
    return frozenset(normalize_text(opts[letter]) for letter in letters if letter in opts)


def _letters_for(existing: Question, texts: frozenset[str]) -> str:
    return ",".join(sorted(str(k).upper() for k, v in options(existing).items() if normalize_text(v) in texts))


def _compare_answers(question: Question, existing: Question) -> Decision:
    new_answer = answer_texts(question)
    old_answer = answer_texts(existing)
    if new_answer and not old_answer:
        return Decision(FILLED, question, existing)
    if new_answer and old_answer and new_answer != old_answer:
        return Decision(CONFLICT, question, existing)
    return Decision(DUPLICATE, question, existing)


def clean_question(question: Question) -> Question:
    cleaned = dict(question)
    text, note = split_note(clean_question_text(str(question.get("q", ""))))
    cleaned["q"] = text
    notes = [str(question["note"])] if question.get("note") else []
    notes += [note] if note else []
    option_key = "opts" if "opts" in question else "op" if "op" in question else None
    if option_key:
        opts = {}
        for key, value in options(question).items():
            label, option_note = split_note(str(value))
            opts[key] = label
            notes += [option_note] if option_note else []
        cleaned[option_key] = opts
    if notes:
        cleaned["note"] = " ".join(dict.fromkeys(notes))
    return cleaned


def load_input(path: Path, subject: str, mode: str, scratch_dir: Path) -> list[Question]:
    if path.suffix.lower() == ".docx":
        return docx_to_quiz(str(path), mode, subject_code=subject, image_dir=str(scratch_dir))
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(f"{path.name}: file JSON phải là danh sách câu hỏi")
        return [clean_question(q) for q in data if isinstance(q, dict)]
    raise ValueError(f"{path.name}: chỉ hỗ trợ .docx và .json")


def _unique_image_name(image_dir: Path, base: str, extension: str) -> str:
    candidate = f"{base}.{extension}"
    counter = 2
    while (image_dir / candidate).exists():
        candidate = f"{base}_{counter}.{extension}"
        counter += 1
    return candidate


def _relocate_images(question: Question, subject: str, image_dir: Path, scratch: Path, write: bool) -> None:
    sources = question.get("imgs") or ([question["img"]] if question.get("img") else [])
    local = [Path(s) for s in sources if Path(s).is_file() and scratch in Path(s).resolve().parents]
    if not local:
        return
    web_dir = PurePath(image_dir).as_posix().rstrip("/")
    moved = []
    for index, source in enumerate(local, start=1):
        base = f"{subject}q{question['id']}" + ("" if len(local) == 1 else f"({index})")
        name = _unique_image_name(image_dir, base, source.suffix.lstrip(".") or "bin")
        if write:
            image_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, image_dir / name)
        moved.append(f"{web_dir}/{name}")
    question["imgs"] = moved
    question["img"] = moved[0]


def _next_id(questions: list[Question]) -> int:
    numeric = [int(q["id"]) for q in questions if str(q.get("id", "")).isdigit()]
    return max(numeric, default=0) + 1


def import_questions(
    inputs: list[Path],
    subject: str,
    data_dir: Path = DEFAULT_DATA_DIR,
    image_dir: Path = Path(DEFAULT_IMAGE_DIR),
    mode: str = "auto",
    threshold: float = DEFAULT_THRESHOLD,
    write: bool = True,
) -> ImportReport:
    target = Path(data_dir) / f"{subject}.json"
    created = not target.exists()
    existing: list[Question] = [] if created else json.loads(target.read_text(encoding="utf-8"))
    report = ImportReport(target=target, created=created)

    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name).resolve()
        incoming = []
        for path in inputs:
            incoming.extend(load_input(Path(path), subject, mode, scratch))
        report.decisions = classify(existing, incoming, threshold)

        result = [dict(q) for q in existing]
        by_id = {str(q.get("id")): q for q in result}
        for decision in report.by_status(FILLED):
            target_question = by_id[str(decision.match.get("id"))]
            target_question["ans"] = _letters_for(target_question, answer_texts(decision.question))

        next_id = _next_id(result)
        for decision in report.added:
            question = dict(decision.question)
            question["id"] = next_id
            next_id += 1
            _relocate_images(question, subject, Path(image_dir), scratch, write)
            decision.question = question
            result.append(question)

    touched = {str(d.question["id"]) for d in report.added} | {str(d.match.get("id")) for d in report.by_status(FILLED)}
    report.issues = [i for i in validate_questions(result) if i.split(":", 1)[0].removeprefix("Câu ") in touched]
    if write and (report.added or report.by_status(FILLED)):
        target.parent.mkdir(parents=True, exist_ok=True)
        if not created:
            shutil.copyfile(target, target.with_name(target.name + ".bak"))
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _preview(question: Optional[Question], width: int = 70) -> str:
    text = " ".join(str((question or {}).get("q", "")).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def format_report(report: ImportReport, write: bool) -> str:
    lines = [
        f"Đích: {report.target} ({'tạo mới' if report.created else 'đã có sẵn'})",
        f"Thêm: {len(report.added)} (mới {len(report.by_status(NEW))}, gần giống {len(report.by_status(NEAR))})"
        f" | Bỏ qua trùng: {len(report.by_status(DUPLICATE))}"
        f" | Bổ sung đáp án: {len(report.by_status(FILLED))}"
        f" | Xung đột: {len(report.by_status(CONFLICT))}",
    ]
    for decision in report.by_status(NEAR):
        lines.append(
            f"  [gần giống {decision.similarity:.0%}] câu mới {decision.question['id']}: {_preview(decision.question)}"
            f"\n      giống câu {decision.match.get('id')}: {_preview(decision.match)}"
        )
    for decision in report.by_status(FILLED):
        lines.append(f"  [bổ sung đáp án] câu {decision.match.get('id')}: {_preview(decision.match)}")
    for decision in report.by_status(CONFLICT):
        old = ", ".join(sorted(answer_set(expected_answer(decision.match))))
        new = _letters_for(decision.match, answer_texts(decision.question)).replace(",", ", ") or "?"
        lines.append(f"  [xung đột] câu {decision.match.get('id')} (cũ {old} / mới {new}): {_preview(decision.match)}")
    for issue in report.issues:
        lines.append(f"  [cảnh báo] {issue}")
    if not write:
        lines.append("Chạy thử: chưa ghi file nào.")
    return "\n".join(lines)


def inbox_batches(inbox: Path) -> list[tuple[str, list[Path]]]:
    batches = []
    for folder in sorted(p for p in Path(inbox).iterdir() if p.is_dir() and p.name != DONE_DIR_NAME):
        files = sorted(f for f in folder.iterdir() if f.suffix.lower() in INPUT_SUFFIXES and not f.name.startswith("~$"))
        if files:
            batches.append((folder.name, files))
    return batches


def _archive(files: list[Path], inbox: Path, subject: str) -> None:
    done = Path(inbox) / DONE_DIR_NAME / subject
    done.mkdir(parents=True, exist_ok=True)
    for path in files:
        destination = done / path.name
        counter = 2
        while destination.exists():
            destination = done / f"{path.stem}_{counter}{path.suffix}"
            counter += 1
        shutil.move(str(path), destination)


def _run_batch(subject: str, inputs: list[Path], args: argparse.Namespace) -> Optional[ImportReport]:
    print(f"=== {subject}: {', '.join(p.name for p in inputs)}")
    if not get_subject(subject):
        print(f"[cảnh báo] Mã môn '{subject}' chưa có trong back/subjects.py, trang web sẽ chưa hiển thị môn này.")
    try:
        report = import_questions(
            inputs, subject, args.data_dir, args.image_dir, args.mode, args.threshold, write=not args.dry_run
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[lỗi] {exc}", file=sys.stderr)
        return None
    print(format_report(report, write=not args.dry_run))
    return report


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Nhập đề mới, so với đề có sẵn và thêm câu chưa có.")
    parser.add_argument("inputs", nargs="*", type=Path, help="File .docx hoặc .json chứa câu hỏi")
    parser.add_argument("--subject", help="Mã môn, ví dụ is385 (bắt buộc khi truyền file trực tiếp)")
    parser.add_argument("--inbox", type=Path, nargs="?", const=DEFAULT_INBOX,
                        help="Xử lý mọi file trong <inbox>/<mã môn>/ (mặc định data/incoming)")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--image-dir", type=Path, default=Path(DEFAULT_IMAGE_DIR))
    parser.add_argument("--mode", choices=["default", "inline", "auto"], default="auto")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help="Ngưỡng gần giống (0-1)")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ báo cáo, không ghi file")
    args = parser.parse_args(argv)

    if args.inbox:
        if not args.inbox.is_dir():
            print(f"[lỗi] Không có thư mục {args.inbox}", file=sys.stderr)
            return 2
        batches = inbox_batches(args.inbox)
        if not batches:
            print(f"Không có file nào trong {args.inbox}/<mã môn>/")
            return 0
    elif args.inputs and args.subject:
        batches = [(args.subject, args.inputs)]
    else:
        parser.error("cần truyền file kèm --subject, hoặc dùng --inbox")

    exit_code = 0
    for subject, inputs in batches:
        report = _run_batch(subject, inputs, args)
        if report is None:
            exit_code = 2
            continue
        if report.by_status(CONFLICT):
            exit_code = max(exit_code, 1)
        elif args.inbox and not args.dry_run:
            _archive(inputs, args.inbox, subject)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
