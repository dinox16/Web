from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from back.quiz import OPTION_KEYS, validate_questions

RE_Q_PREFIX = re.compile(r"^\s*(?:Câu\s*)?(\d+)\s*([.)\:\-–])\s*", re.IGNORECASE)
RE_Q_PREFIX_MARKDOWN = re.compile(
    r"^\s*\*{1,2}\s*(?:Câu\s*)?(\d+)\s*(?:\*{1,2}\s*)?([.)\:\-–])\s*",
    re.IGNORECASE,
)
RE_OPT_LINE = re.compile(r"^\s*([A-Da-d])\s*([.)\:\-–])\s*(.+?)\s*$")
RE_OPT_LINE_MD = re.compile(r"^\s*\*{2}\s*([A-Da-d])\s*([.)\:\-–])\s*(.+?)\s*\*{2}\s*$")
RE_OPT_MARK = re.compile(r"\b([A-D])\s*([.)\:\-–])\s*")
RE_INLINE_FIRST_OPTION = re.compile(r"(?<=[?:.])\s+A\s*[.)]\s+(\S.*)$")
RE_SCORE_PREFIX = re.compile(r"^\(\s*\d+(?:[.,]\d+)?\s*(?:points?|điểm)\s*\)\s*", re.IGNORECASE)
RE_NOTE = re.compile(r"\s*\*\(((?:[^()]|\([^()]*\))*)\)\.?\*")
RE_TRAILING_SECTION = re.compile(r"\s+(?:-{3,}|#{1,6}\s).*$")
RE_TRAILING_STAR = re.compile(r"\s+\*$")
RE_SECTION_LINE = re.compile(r"^(?:#{1,6}\s|-{3,}$|\*{3,}$|_{3,}$|(?:#+\s*)?PHẦN\s+[IVXLC\d]+\b)", re.IGNORECASE)

IMAGE_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/bmp": "bmp",
    "image/tiff": "tiff",
    "image/webp": "webp",
    "image/x-emf": "emf",
    "image/emf": "emf",
    "image/x-wmf": "wmf",
    "image/wmf": "wmf",
}

ImageMap = Dict[int, List[str]]


@dataclass
class RunSpan:
    start: int
    end: int
    bold: bool


class OptionLine(NamedTuple):
    key: str
    text: str
    answer: str
    note: str


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def normalize_line_for_parse(line: str) -> str:
    text = norm(line)
    text = re.sub(r"^\s*\*{1,2}\s*(Câu\s*\d+)\s*\*{1,2}\s*([.)\:\-–])", r"\1\2", text, count=1, flags=re.IGNORECASE)
    text = re.sub(r"^\s*(Câu\s*)(\d+)\s*\*{1,2}\s*([.)\:\-–])", r"\1\2\3", text, count=1, flags=re.IGNORECASE)
    text = re.sub(r"\*{2,}", "", text)
    return norm(text)


def clean_question_text(text: str) -> str:
    text = RE_SCORE_PREFIX.sub("", norm(text))
    text = re.sub(r"^\*+\s*", "", text)
    return re.sub(r"\s*\*+$", "", text)


def split_note(text: str) -> Tuple[str, str]:
    notes = [norm(n) for n in RE_NOTE.findall(text)]
    cleaned = RE_TRAILING_SECTION.sub("", RE_NOTE.sub("", text))
    return norm(cleaned), " ".join(notes)


def is_section_line(line: str) -> bool:
    return bool(RE_SECTION_LINE.match(line))


def match_question_prefix(line: str) -> Optional[re.Match]:
    line = RE_SCORE_PREFIX.sub("", norm(line))
    return RE_Q_PREFIX_MARKDOWN.match(line) or RE_Q_PREFIX.match(normalize_line_for_parse(line))


def question_number_from_line(line: str) -> Optional[int]:
    match = match_question_prefix(line)
    return int(match.group(1)) if match else None


def question_text_from_line(line: str) -> str:
    normalized = normalize_line_for_parse(RE_SCORE_PREFIX.sub("", norm(line)))
    match = RE_Q_PREFIX.match(normalized)
    return clean_question_text(normalized[match.end():] if match else normalized)


def iter_paragraphs(doc: Document) -> Iterator[Paragraph]:
    yield from _iter_block(doc.element.body, doc)


def _iter_block(element, parent) -> Iterator[Paragraph]:
    for child in element.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            for row in child.iterchildren(qn("w:tr")):
                for cell in row.iterchildren(qn("w:tc")):
                    yield from _iter_block(cell, parent)
        elif child.tag == qn("w:sdt"):
            content = child.find(qn("w:sdtContent"))
            if content is not None:
                yield from _iter_block(content, parent)


def paragraph_spans(paragraph) -> Tuple[str, List[RunSpan]]:
    parts: List[str] = []
    spans: List[RunSpan] = []
    position = 0
    for run in paragraph.runs:
        text = run.text or ""
        if not text:
            continue
        parts.append(text)
        spans.append(RunSpan(position, position + len(text), bool(run.bold)))
        position += len(text)
    return "".join(parts), spans


def any_bold_in_range(spans: List[RunSpan], start: int, end: int) -> bool:
    return any(span.bold and span.end > start and span.start < end for span in spans)


def detect_markdown_wrapped_answer_key(line: str) -> str:
    match = RE_OPT_LINE_MD.match(norm(line))
    return match.group(1).upper() if match else ""


def parse_option_line(raw_line: str) -> Optional[OptionLine]:
    line = norm(raw_line)
    markdown = RE_OPT_LINE_MD.match(line)
    if markdown:
        key = markdown.group(1).upper()
        text, note = split_note(markdown.group(3))
        return OptionLine(key, text, key, note)

    match = RE_OPT_LINE.match(normalize_line_for_parse(line))
    if not match:
        return None
    key = match.group(1).upper()
    text, note = split_note(match.group(3))
    starred = bool(RE_TRAILING_STAR.search(text))
    if starred:
        text = norm(RE_TRAILING_STAR.sub("", text))
    return OptionLine(key, text, key if starred else "", note)


def detect_mcq_answer_from_paragraph(paragraph) -> str:
    raw_text, spans = paragraph_spans(paragraph)
    text = norm(raw_text)

    markdown_key = detect_markdown_wrapped_answer_key(text)
    if markdown_key:
        return markdown_key
    if not any(span.bold for span in spans):
        return ""
    match = RE_OPT_LINE.match(text)
    return match.group(1).upper() if match else ""


@dataclass
class _Draft:
    number: Optional[int]
    q: str
    opts: Dict[str, str] = field(default_factory=lambda: dict.fromkeys(OPTION_KEYS, ""))
    ans: str = ""
    notes: List[str] = field(default_factory=list)
    in_options: bool = False

    def set_answer(self, key: str) -> None:
        if key and not self.ans:
            self.ans = key

    def add_note(self, note: str) -> None:
        if note:
            self.notes.append(note)

    def last_option_key(self) -> Optional[str]:
        return next((k for k in reversed(OPTION_KEYS) if self.opts[k]), None)

    def is_complete(self) -> bool:
        return bool(self.q) and sum(1 for k in OPTION_KEYS if self.opts[k]) >= 2

    def to_item(self, images: Optional[ImageMap]) -> Dict:
        item = {"id": 0, "q": self.q, "opts": dict(self.opts), "ans": self.ans, "type": "mcq"}
        if self.notes:
            item["note"] = " ".join(self.notes)
        attach_images(item, self.number, images)
        return item


def _new_draft(number: Optional[int], text: str) -> _Draft:
    text, note = split_note(text)
    draft = _Draft(number=number, q=text)
    draft.add_note(note)
    inline = RE_INLINE_FIRST_OPTION.search(text)
    if inline:
        draft.q = norm(text[:inline.start()])
        draft.opts["A"] = norm(inline.group(1))
        draft.in_options = True
    return draft


def parse_default(doc: Document, qno_to_imgs: Optional[ImageMap] = None) -> List[Dict]:
    quiz: List[Dict] = []
    draft: Optional[_Draft] = None

    def finish() -> None:
        if draft and draft.is_complete():
            quiz.append(draft.to_item(qno_to_imgs))

    for paragraph in iter_paragraphs(doc):
        raw_line = norm(paragraph.text)
        if not raw_line or is_section_line(raw_line):
            continue

        if match_question_prefix(raw_line):
            finish()
            draft = _new_draft(question_number_from_line(raw_line), question_text_from_line(raw_line))
            continue

        if draft is None:
            draft = _new_draft(None, clean_question_text(normalize_line_for_parse(raw_line)))
            continue

        option = parse_option_line(raw_line)
        if option:
            draft.in_options = True
            draft.opts[option.key] = option.text
            draft.add_note(option.note)
            draft.set_answer(option.answer or detect_mcq_answer_from_paragraph(paragraph))
            continue

        text, note = split_note(normalize_line_for_parse(raw_line))
        draft.add_note(note)
        if not text:
            continue
        last_key = draft.last_option_key() if draft.in_options else None
        if last_key:
            draft.opts[last_key] = norm(f"{draft.opts[last_key]} {text}")
            draft.set_answer(detect_mcq_answer_from_paragraph(paragraph))
        else:
            draft.q = norm(f"{draft.q} {clean_question_text(text)}")

    finish()
    return _renumber(quiz)


def split_inline_question_and_options(
    text: str,
) -> Optional[Tuple[str, Dict[str, str], Dict[str, Tuple[int, int]]]]:
    marks = list(RE_OPT_MARK.finditer(text))
    if len(marks) < 2:
        return None
    keys = [m.group(1).upper() for m in marks]
    if "A" not in keys or "B" not in keys:
        return None

    question = norm(text[:marks[0].start()])
    opts = dict.fromkeys(OPTION_KEYS, "")
    ranges: Dict[str, Tuple[int, int]] = {}
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        key = mark.group(1).upper()
        opts[key] = norm(text[mark.end():end])
        ranges[key] = (mark.start(), end)

    if not question or sum(1 for k in OPTION_KEYS if opts[k]) < 2:
        return None
    return question, opts, ranges


def parse_inline(doc: Document, qno_to_imgs: Optional[ImageMap] = None) -> List[Dict]:
    quiz: List[Dict] = []
    for paragraph in iter_paragraphs(doc):
        raw_text, spans = paragraph_spans(paragraph)
        if not norm(raw_text):
            continue
        prefix = RE_Q_PREFIX.match(raw_text)
        offset = prefix.end() if prefix else 0
        split = split_inline_question_and_options(raw_text[offset:])
        if not split:
            continue

        question, opts, ranges = split
        answer = next(
            (k for k in OPTION_KEYS if k in ranges and any_bold_in_range(spans, ranges[k][0] + offset, ranges[k][1] + offset)),
            "",
        )
        draft = _new_draft(int(prefix.group(1)) if prefix else None, clean_question_text(question))
        for key, value in opts.items():
            text, note = split_note(value)
            draft.opts[key] = text
            draft.add_note(note)
        draft.set_answer(answer)
        quiz.append(draft.to_item(qno_to_imgs))
    return _renumber(quiz)


def _renumber(quiz: List[Dict]) -> List[Dict]:
    for index, item in enumerate(quiz, start=1):
        item["id"] = index
    return quiz


def detect_mode(doc: Document) -> str:
    inline_hits = option_line_hits = markdown_question_hits = 0
    for checked, paragraph in enumerate(p for p in iter_paragraphs(doc) if norm(p.text)):
        if checked >= 50:
            break
        text = norm(paragraph.text)
        normalized = normalize_line_for_parse(text)
        inline_hits += bool(split_inline_question_and_options(normalized))
        option_line_hits += bool(RE_OPT_LINE.match(normalized))
        markdown_question_hits += bool(RE_Q_PREFIX_MARKDOWN.match(text))

    if markdown_question_hits and option_line_hits >= 2:
        return "default"
    if inline_hits >= 2 and inline_hits >= option_line_hits:
        return "inline"
    return "default"


def extract_question_images(doc: Document, subject_code: str, out_dir: str) -> ImageMap:
    os.makedirs(out_dir, exist_ok=True)
    paragraphs = list(iter_paragraphs(doc))
    starts = [
        (question_number_from_line(p.text), index)
        for index, p in enumerate(paragraphs)
        if norm(p.text) and match_question_prefix(p.text)
    ]
    web_dir = PurePath(out_dir).as_posix().rstrip("/")

    images: ImageMap = {}
    for position, (number, start) in enumerate(starts):
        end = starts[position + 1][1] if position + 1 < len(starts) else len(paragraphs)
        rel_ids = list(dict.fromkeys(
            rid for p in paragraphs[start:end] for rid in re.findall(r'r:embed="(rId\d+)"', p._p.xml)
        ))
        parts = [doc.part.related_parts[rid] for rid in rel_ids if rid in doc.part.related_parts]
        for index, part in enumerate(parts, start=1):
            extension = IMAGE_EXTENSIONS.get((getattr(part, "content_type", "") or "").lower(), "bin")
            suffix = "" if len(parts) == 1 else f"({index})"
            filename = f"{subject_code}q{number}{suffix}.{extension}"
            Path(out_dir, filename).write_bytes(part.blob)
            images.setdefault(number, []).append(f"{web_dir}/{filename}")
    return images


def attach_images(item: Dict, number: Optional[int], images: Optional[ImageMap]) -> None:
    paths = (images or {}).get(number) if number else None
    if paths:
        item["imgs"] = paths
        item["img"] = paths[0]


def docx_to_quiz(docx_path: str, mode: str, subject_code: str = "", image_dir: str = "static/pic") -> List[Dict]:
    doc = Document(docx_path)
    images = extract_question_images(doc, subject_code, image_dir) if subject_code else {}
    if mode == "auto":
        mode = detect_mode(doc)
    if mode == "default":
        return parse_default(doc, images)
    if mode == "inline":
        return parse_inline(doc, images)
    raise ValueError("mode phải là default, inline hoặc auto")


def main() -> int:
    parser = argparse.ArgumentParser(description="Chuyển đề trắc nghiệm DOCX sang JSON.")
    parser.add_argument("input", help="Đường dẫn file .docx")
    parser.add_argument("--mode", choices=["default", "inline", "auto"], default="auto")
    parser.add_argument("-o", "--output", default="", help="File .json đầu ra (mặc định: stdout)")
    parser.add_argument("--pretty", action="store_true", help="In JSON có thụt lề")
    parser.add_argument("--subject", default="", help="Mã môn để xuất ảnh: <subject>q<số câu>(n).*")
    parser.add_argument("--image-dir", default="static/pic", help="Thư mục lưu ảnh")
    args = parser.parse_args()

    quiz = docx_to_quiz(args.input, args.mode, subject_code=args.subject, image_dir=args.image_dir)
    output = json.dumps(quiz, ensure_ascii=False, indent=2 if args.pretty else None)
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
    else:
        print(output)

    issues = validate_questions(quiz)
    for issue in issues:
        print(f"[cảnh báo] {issue}", file=sys.stderr)
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
