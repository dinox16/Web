import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from docx import Document

from back.import_quiz import CONFLICT, DUPLICATE, FILLED, NEAR, NEW, fingerprint, import_questions, main
from tests.test_tools_parse import _png_1px

EXISTING = [
    {"id": 1, "q": "HTML là viết tắt của?", "opts": {"A": "Hyper Text Markup Language", "B": "High Tech Modern Language"}, "ans": "A", "type": "mcq"},
    {"id": 2, "q": "Thẻ nào tạo chữ in đậm?", "opts": {"A": "<b>", "B": "<i>"}, "ans": "A", "type": "mcq"},
    {"id": 3, "q": "CSS là viết tắt của?", "opts": {"A": "Cascading Style Sheets", "B": "Computer Style Sheets"}, "ans": "", "type": "mcq"},
    {"id": 4, "q": "Phần mở rộng của tập tin HTML là?", "opts": {"A": ".htm", "B": ".html", "C": ".xhtml", "D": ".htm và .html"}, "ans": "D", "type": "mcq"},
]


def _write_docx(path: Path, questions, image: Path | None = None) -> Path:
    doc = Document()
    for number, (text, opts, answer) in enumerate(questions, start=1):
        doc.add_paragraph(f"Câu {number}. {text}")
        if image and number == 1:
            doc.add_paragraph().add_run().add_picture(str(image))
        for key, label in opts.items():
            paragraph = doc.add_paragraph()
            paragraph.add_run(f"{key}. ")
            paragraph.add_run(label).bold = key == answer
    doc.save(path)
    return path


class ImportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.data_dir = self.tmp / "data"
        self.image_dir = self.tmp / "static" / "pic"
        self.data_dir.mkdir()

    def seed(self, questions=EXISTING):
        (self.data_dir / "is385.json").write_text(json.dumps(questions, ensure_ascii=False), encoding="utf-8")

    def stored(self, subject="is385"):
        return json.loads((self.data_dir / f"{subject}.json").read_text(encoding="utf-8"))

    def run_import(self, *inputs, subject="is385", **kwargs):
        return import_questions(list(inputs), subject, self.data_dir, self.image_dir, **kwargs)


class TestFingerprint(unittest.TestCase):
    def test_ignores_case_punctuation_and_option_order(self):
        a = {"q": "HTML là viết tắt của?", "opts": {"A": "x", "B": "Y"}}
        b = {"q": "html là VIẾT TẮT của", "opts": {"A": "y.", "B": "x"}}
        self.assertEqual(fingerprint(a), fingerprint(b))

    def test_reads_legacy_option_key(self):
        self.assertEqual(fingerprint({"q": "Q", "opts": {"A": "x"}}), fingerprint({"q": "Q", "op": {"A": "x"}}))


class TestImportNewSubject(ImportTestCase):
    def test_creates_file_with_sequential_ids_and_images(self):
        image = self.tmp / "hinh.png"
        image.write_bytes(_png_1px())
        source = _write_docx(self.tmp / "de.docx", [
            ("Hình nào là logo?", {"A": "x", "B": "y"}, "A"),
            ("Câu thứ hai?", {"A": "m", "B": "n"}, "B"),
        ], image=image)

        report = self.run_import(source, subject="cs999")

        self.assertTrue(report.created)
        stored = self.stored("cs999")
        self.assertEqual([q["id"] for q in stored], [1, 2])
        self.assertEqual([q["ans"] for q in stored], ["A", "B"])
        self.assertTrue(stored[0]["img"].endswith("/cs999q1.png"))
        self.assertTrue((self.image_dir / "cs999q1.png").exists())
        self.assertFalse((self.data_dir / "cs999.json.bak").exists())


class TestImportIntoExisting(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.seed()

    def test_classifies_and_appends(self):
        source = _write_docx(self.tmp / "moi.docx", [
            ("html là VIẾT TẮT của", {"A": "High Tech Modern Language", "B": "Hyper Text Markup Language"}, "B"),
            ("Thẻ nào tạo chữ in đậm?", {"A": "<b>", "B": "<i>"}, "B"),
            ("CSS là viết tắt của?", {"A": "Cascading Style Sheets", "B": "Computer Style Sheets"}, "A"),
            ("Phần mở rộng của một tập tin HTML là?", {"A": ".htm", "B": ".html", "C": ".xhtml", "D": ".htm và .html"}, "D"),
            ("JavaScript chạy ở đâu?", {"A": "Trình duyệt", "B": "Máy in"}, "A"),
        ])

        report = self.run_import(source)

        self.assertEqual([d.status for d in report.decisions], [DUPLICATE, CONFLICT, FILLED, NEAR, NEW])
        stored = self.stored()
        self.assertEqual([q["id"] for q in stored], [1, 2, 3, 4, 5, 6])
        self.assertEqual(stored[1]["ans"], "A")
        self.assertEqual(stored[2]["ans"], "A")
        self.assertEqual(stored[4]["q"], "Phần mở rộng của một tập tin HTML là?")
        self.assertEqual(stored[5]["q"], "JavaScript chạy ở đâu?")
        self.assertEqual(report.by_status(NEAR)[0].match["id"], 4)
        self.assertTrue((self.data_dir / "is385.json.bak").exists())

    def test_answers_compared_by_option_text_when_order_changes(self):
        source = self.tmp / "dao.json"
        source.write_text(json.dumps([
            {"q": "CSS là viết tắt của?", "opts": {"A": "Computer Style Sheets", "B": "Cascading Style Sheets"}, "ans": "B"},
            {"q": "Thẻ nào tạo chữ in đậm?", "opts": {"A": "<i>", "B": "<b>"}, "ans": "B"},
            {"q": "HTML là viết tắt của?", "opts": {"A": "High Tech Modern Language", "B": "Hyper Text Markup Language"}, "ans": "A"},
        ], ensure_ascii=False), encoding="utf-8")

        report = self.run_import(source)

        self.assertEqual([d.status for d in report.decisions], [FILLED, DUPLICATE, CONFLICT])
        self.assertEqual(self.stored()[2]["ans"], "A")

    def test_dry_run_writes_nothing(self):
        source = _write_docx(self.tmp / "moi.docx", [("Câu hoàn toàn mới?", {"A": "x", "B": "y"}, "A")])
        before = (self.data_dir / "is385.json").read_text(encoding="utf-8")
        report = self.run_import(source, write=False)
        self.assertEqual(len(report.by_status(NEW)), 1)
        self.assertEqual((self.data_dir / "is385.json").read_text(encoding="utf-8"), before)
        self.assertFalse((self.data_dir / "is385.json.bak").exists())

    def test_nothing_new_leaves_file_untouched(self):
        source = self.tmp / "cu.json"
        source.write_text(json.dumps(EXISTING[:2], ensure_ascii=False), encoding="utf-8")
        report = self.run_import(source)
        self.assertEqual(len(report.by_status(DUPLICATE)), 2)
        self.assertFalse((self.data_dir / "is385.json.bak").exists())

    def test_duplicates_inside_new_input_added_once(self):
        source = self.tmp / "moi.json"
        source.write_text(json.dumps([
            {"id": 1, "q": "Câu A?", "opts": {"A": "1", "B": "2"}, "ans": "A"},
            {"id": 2, "q": "câu a", "opts": {"A": "2", "B": "1"}, "ans": "B"},
        ], ensure_ascii=False), encoding="utf-8")
        report = self.run_import(source)
        self.assertEqual([d.status for d in report.decisions], [NEW, DUPLICATE])
        self.assertEqual(len(self.stored()), 5)

    def test_does_not_overwrite_existing_images(self):
        self.image_dir.mkdir(parents=True)
        (self.image_dir / "is385q5.png").write_bytes(b"old")
        image = self.tmp / "hinh.png"
        image.write_bytes(_png_1px())
        source = _write_docx(self.tmp / "moi.docx", [("Hình mới?", {"A": "x", "B": "y"}, "A")], image=image)

        self.run_import(source)

        self.assertEqual((self.image_dir / "is385q5.png").read_bytes(), b"old")
        self.assertTrue(self.stored()[-1]["img"].endswith("/is385q5_2.png"))
        self.assertTrue((self.image_dir / "is385q5_2.png").exists())

    def test_reports_problems_only_for_new_questions(self):
        self.seed(EXISTING + [{"id": 9, "q": "Cũ lỗi", "opts": {"A": "x", "B": "x"}, "ans": "A"}])
        source = self.tmp / "moi.json"
        source.write_text(json.dumps([{"q": "Mới thiếu đáp án?", "opts": {"A": "1", "B": "2"}, "ans": ""}]), encoding="utf-8")
        report = self.run_import(source)
        self.assertEqual(report.issues, ["Câu 10: chưa có đáp án."])


class TestCli(ImportTestCase):
    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main([*map(str, args), "--data-dir", str(self.data_dir), "--image-dir", str(self.image_dir)])
        return code, output.getvalue()

    def test_exit_code_signals_conflicts(self):
        self.seed()
        clean = self.tmp / "sach.json"
        clean.write_text(json.dumps([{"q": "Mới?", "opts": {"A": "1", "B": "2"}, "ans": "A"}]), encoding="utf-8")
        conflict = self.tmp / "xungdot.json"
        conflict.write_text(json.dumps([dict(EXISTING[1], ans="B")], ensure_ascii=False), encoding="utf-8")

        code, output = self.cli(clean, "--subject", "is385")
        self.assertEqual(code, 0)
        self.assertIn("Thêm: 1", output)

        code, output = self.cli(conflict, "--subject", "is385")
        self.assertEqual(code, 1)
        self.assertIn("[xung đột] câu 2 (cũ A / mới B)", output)

    def test_unknown_subject_warns_but_creates(self):
        source = self.tmp / "moi.json"
        source.write_text(json.dumps([{"q": "Q?", "opts": {"A": "1", "B": "2"}, "ans": "A"}]), encoding="utf-8")
        code, output = self.cli(source, "--subject", "xyz000")
        self.assertEqual(code, 0)
        self.assertIn("chưa có trong back/subjects.py", output)
        self.assertIn("tạo mới", output)
        self.assertTrue((self.data_dir / "xyz000.json").exists())

    def make_inbox(self):
        inbox = self.tmp / "incoming"
        (inbox / "is385").mkdir(parents=True)
        (inbox / "cs999").mkdir()
        (inbox / "is385" / "xungdot.json").write_text(json.dumps([dict(EXISTING[1], ans="B")], ensure_ascii=False), encoding="utf-8")
        _write_docx(inbox / "cs999" / "de1.docx", [("Câu môn mới?", {"A": "x", "B": "y"}, "A")])
        (inbox / "cs999" / "~$de1.docx").write_bytes(b"lock")
        return inbox

    def test_inbox_processes_each_subject_folder(self):
        self.seed()
        inbox = self.make_inbox()

        code, output = self.cli("--inbox", inbox)

        self.assertEqual(code, 1)
        self.assertIn("=== cs999: de1.docx", output)
        self.assertEqual(self.stored("cs999")[0]["q"], "Câu môn mới?")
        self.assertTrue((inbox / "_done" / "cs999" / "de1.docx").exists())
        self.assertTrue((inbox / "is385" / "xungdot.json").exists())

    def test_inbox_dry_run_moves_nothing(self):
        self.seed()
        inbox = self.make_inbox()
        self.cli("--inbox", inbox, "--dry-run")
        self.assertTrue((inbox / "cs999" / "de1.docx").exists())
        self.assertFalse((self.data_dir / "cs999.json").exists())

    def test_rerun_after_archive_is_idempotent(self):
        inbox = self.make_inbox()
        shutil.rmtree(inbox / "is385")
        self.cli("--inbox", inbox)
        (inbox / "cs999" / "de1.docx").parent.mkdir(exist_ok=True)
        shutil.copy(inbox / "_done" / "cs999" / "de1.docx", inbox / "cs999" / "de1.docx")
        code, output = self.cli("--inbox", inbox)
        self.assertEqual(code, 0)
        self.assertIn("Bỏ qua trùng: 1", output)
        self.assertEqual(len(self.stored("cs999")), 1)
        self.assertTrue((inbox / "_done" / "cs999" / "de1_2.docx").exists())

    def test_requires_subject_or_inbox(self):
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            main([str(self.tmp / "a.json")])

    def test_bad_input_returns_error(self):
        code, _ = self.cli(self.tmp / "khong-co.txt", "--subject", "is385")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
