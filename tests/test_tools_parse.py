from __future__ import annotations

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

from docx import Document

from back.tools import (
    RE_OPT_LINE,
    RE_Q_PREFIX,
    RunSpan,
    any_bold_in_range,
    clean_question_text,
    detect_markdown_wrapped_answer_key,
    detect_mcq_answer_from_paragraph,
    extract_question_images,
    match_question_prefix,
    normalize_line_for_parse,
    parse_default,
    parse_inline,
    parse_option_line,
    question_number_from_line,
)

def _png_1px() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\xff\xff")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def _para(text: str, bold_ranges: list[tuple[int, int]] | None = None):
    bold_positions = {i for start, end in bold_ranges or [] for i in range(start, end)}
    runs = []
    i = 0
    while i < len(text):
        is_bold = i in bold_positions
        j = i + 1
        while j < len(text) and (j in bold_positions) == is_bold:
            j += 1
        runs.append(SimpleNamespace(text=text[i:j], bold=is_bold))
        i = j
    return SimpleNamespace(text=text, runs=runs)


def _bold_option(doc, text: str, bold_part: str) -> None:
    paragraph = doc.add_paragraph()
    before, after = text.split(bold_part, 1)
    paragraph.add_run(before)
    paragraph.add_run(bold_part).bold = True
    paragraph.add_run(after)


class TestQuestionPrefix(unittest.TestCase):
    def test_markdown_prefix(self):
        line = "**Câu 10.** Đâu là tag tạo ra chữ in đậm?"
        normalized = normalize_line_for_parse(line)
        self.assertTrue(RE_Q_PREFIX.match(normalized))
        self.assertEqual(question_number_from_line(line), 10)
        self.assertIsNotNone(match_question_prefix(line))
        match = RE_Q_PREFIX.match(normalized)
        self.assertIn("tag tạo ra chữ in đậm", clean_question_text(normalized[match.end():]))

    def test_score_prefix_removed(self):
        self.assertEqual(clean_question_text("(0.250 Point) Tệp Web User control có đuôi gì?"), "Tệp Web User control có đuôi gì?")
        self.assertEqual(question_number_from_line("(0.250 Point) Câu 7. Hỏi gì?"), 7)


class TestOptionLines(unittest.TestCase):
    def test_regex_matches_tag_option(self):
        match = RE_OPT_LINE.match(normalize_line_for_parse("A. `<b>`"))
        self.assertEqual(match.group(1), "A")

    def test_note_is_split_from_option(self):
        option = parse_option_line('D. `<body background-color="yellow">` *(Lưu ý: dùng style.)*')
        self.assertEqual(option.text, '`<body background-color="yellow">`')
        self.assertEqual(option.note, "Lưu ý: dùng style.")
        self.assertEqual(option.answer, "")

    def test_note_with_inner_asterisk(self):
        option = parse_option_line("D. 6 *(Tổng số phần tử là 3 * 2 = 6).*")
        self.assertEqual(option.text, "6")
        self.assertEqual(option.note, "Tổng số phần tử là 3 * 2 = 6")

    def test_trailing_star_marks_answer(self):
        option = parse_option_line("B. ExecuteNonQuery. *")
        self.assertEqual((option.key, option.text, option.answer), ("B", "ExecuteNonQuery.", "B"))

    def test_trailing_section_removed(self):
        option = parse_option_line("D. Try và Catch --- ### PHẦN III: LẬP TRÌNH WEB")
        self.assertEqual(option.text, "Try và Catch")

    def test_markdown_wrapped_answer(self):
        option = parse_option_line("**D. .htm và .html**")
        self.assertEqual((option.key, option.text, option.answer), ("D", ".htm và .html", "D"))
        self.assertEqual(detect_markdown_wrapped_answer_key("**Câu 29.** Phần mở rộng"), "")
        self.assertEqual(detect_markdown_wrapped_answer_key("A. .htm"), "")


class TestBoldDetection(unittest.TestCase):
    def test_bold_option(self):
        text = "A. `<b>`"
        self.assertEqual(detect_mcq_answer_from_paragraph(_para(text, [(text.index("<"), len(text))])), "A")

    def test_markdown_without_bold(self):
        self.assertEqual(detect_mcq_answer_from_paragraph(_para("**D. .htm và .html**")), "D")

    def test_no_bold(self):
        self.assertEqual(detect_mcq_answer_from_paragraph(_para("B. bold")), "")

    def test_question_line_ignored(self):
        self.assertEqual(detect_mcq_answer_from_paragraph(_para("**Câu 10.** Hỏi?", [(0, 9)])), "")

    def test_any_bold_in_range(self):
        spans = [RunSpan(0, 3, False), RunSpan(3, 8, True)]
        self.assertTrue(any_bold_in_range(spans, 4, 7))
        self.assertFalse(any_bold_in_range(spans, 0, 3))


class TestParseDefault(unittest.TestCase):
    def test_bold_answers(self):
        doc = Document()
        doc.add_paragraph("**Câu 10.** Đâu là tag tạo ra chữ in đậm?")
        _bold_option(doc, "A. `<b>`", "`<b>`")
        for line in ("B. bold", "C. `<bld>`", "D. `<bb>`"):
            doc.add_paragraph(line)
        doc.add_paragraph("**Câu 11.** Đâu là tag tạo ra màu nền của web?")
        for line in ('A. `<body color="yellow">`', 'B. `<body bgcolor="yellow">`', "C. `<background>`"):
            doc.add_paragraph(line)
        _bold_option(doc, 'D. `<body background-color="yellow">`', "background-color")

        quiz = parse_default(doc)
        self.assertEqual([q["ans"] for q in quiz], ["A", "D"])
        self.assertEqual([q["id"] for q in quiz], [1, 2])

    def test_markdown_answer_and_section_heading(self):
        doc = Document()
        doc.add_paragraph("**Câu 29.** Phần mở rộng của tập tin HTML là?")
        for line in ("A. .htm", "B. .html", "C. xhtml", "**D. .htm và .html**", "### PHẦN III: ASP.NET"):
            doc.add_paragraph(line)
        doc.add_paragraph("Câu 30. Câu hỏi tiếp?")
        for line in ("A. x", "B. y *"):
            doc.add_paragraph(line)

        first, second = parse_default(doc)
        self.assertEqual((first["ans"], first["opts"]["D"]), ("D", ".htm và .html"))
        self.assertEqual(second["ans"], "B")

    def test_inline_first_option_in_question_line(self):
        doc = Document()
        doc.add_paragraph("Câu 145. (0.250 Point) Namespace nào dùng cho Web? A. System.Windows.Forms")
        for line in ("B. System.Web", "C. System.Security", "D. System.Net"):
            doc.add_paragraph(line)
        (item,) = parse_default(doc)
        self.assertEqual(item["q"], "Namespace nào dùng cho Web?")
        self.assertEqual(item["opts"]["A"], "System.Windows.Forms")

    def test_note_line_attached_to_question(self):
        doc = Document()
        doc.add_paragraph("Câu 1. Hỏi?")
        for line in ("A. x", "B. y", "*(Lưu ý: giải thích.)*"):
            doc.add_paragraph(line)
        (item,) = parse_default(doc)
        self.assertEqual(item["opts"]["B"], "y")
        self.assertEqual(item["note"], "Lưu ý: giải thích.")

    def test_reads_questions_inside_tables(self):
        doc = Document()
        cell = doc.add_table(rows=1, cols=1).cell(0, 0)
        cell.paragraphs[0].text = "Câu 1. Trong bảng?"
        for line in ("A. có", "B. không"):
            cell.add_paragraph(line)
        (item,) = parse_default(doc)
        self.assertEqual(item["q"], "Trong bảng?")


class TestParseInline(unittest.TestCase):
    def test_inline_with_bold(self):
        doc = Document()
        paragraph = doc.add_paragraph()
        paragraph.add_run("1. Thủ đô Pháp? A. Paris ")
        paragraph.runs[0].bold = False
        paragraph.add_run("B. Lyon").bold = True
        (item,) = parse_inline(doc)
        self.assertEqual((item["q"], item["ans"], item["opts"]["A"]), ("Thủ đô Pháp?", "B", "Paris"))


class TestImages(unittest.TestCase):
    def test_image_paths_use_forward_slashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp, "x.png")
            image.write_bytes(_png_1px())
            doc = Document()
            doc.add_paragraph("Câu 3. Hình nào?")
            doc.add_paragraph().add_run().add_picture(str(image))
            out_dir = str(Path(tmp, "static", "pic"))
            paths = extract_question_images(doc, "is385", out_dir)
            self.assertEqual(len(paths[3]), 1)
            self.assertTrue(paths[3][0].endswith("/is385q3.png"))
            self.assertNotIn("\\", paths[3][0])
            self.assertTrue(Path(out_dir, "is385q3.png").exists())


if __name__ == "__main__":
    unittest.main()
