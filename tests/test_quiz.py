import unittest

from back.quiz import (
    InvalidSubmission,
    answer_set,
    check_answer,
    find_question,
    grade,
    normalize_text,
    parse_submission,
    public_questions,
    validate_questions,
)

QUESTIONS = [
    {"id": 1, "q": "Q1", "opts": {"A": "a", "B": "b"}, "ans": "A", "type": "mcq", "note": "vì a"},
    {"id": 2, "q": "Q2", "opts": {"A": "a", "B": "b", "C": "c"}, "ans": "A,C", "type": "mcq"},
    {"id": 3, "q": "Q3", "opts": {"A": "a", "B": "b"}, "ans": "", "type": "mcq"},
    {"id": 4, "q": "Q4", "type": "short", "keywords": ["đồ thị", "đỉnh"]},
]


class TestQuiz(unittest.TestCase):
    def test_public_questions_hide_answers(self):
        public = public_questions(QUESTIONS)
        for question in public:
            self.assertFalse({"ans", "keywords", "note"} & question.keys())
        self.assertIn("ans", QUESTIONS[0])

    def test_answer_set(self):
        self.assertEqual(answer_set("A"), {"A"})
        self.assertEqual(answer_set("a, c"), {"A", "C"})
        self.assertEqual(answer_set("AC"), {"A", "C"})
        self.assertEqual(answer_set(["b"]), {"B"})
        self.assertEqual(answer_set(None), frozenset())

    def test_normalize_text_handles_d_stroke(self):
        self.assertEqual(normalize_text("Đồ thị, ĐỈNH!"), "do thi dinh")

    def test_grade_skips_ungraded_questions(self):
        answers = parse_submission({"1": "A", "2": ["C", "A"], "3": "B", "4": "Đồ thị có nhiều đỉnh"}, QUESTIONS)
        result = grade(QUESTIONS, answers)
        self.assertEqual((result["correct"], result["total"], result["ungraded"], result["score"]), (3, 3, 1, 100))
        self.assertEqual(result["details"][0]["note"], "vì a")

    def test_keyword_requires_whole_words(self):
        result = grade(QUESTIONS, parse_submission({"4": "đồ thịnh đỉnhx"}, QUESTIONS))
        self.assertFalse(result["details"][3]["correct"])

    def test_list_submission_is_padded(self):
        self.assertEqual(parse_submission(["A"], QUESTIONS), ["A", "", "", ""])

    def test_invalid_submission(self):
        for payload in (None, 5, "A"):
            with self.assertRaises(InvalidSubmission):
                parse_submission(payload, QUESTIONS)

    def test_public_questions_flag_multi_answer(self):
        public = {q["id"]: q for q in public_questions(QUESTIONS)}
        self.assertFalse(public[1]["multi"])
        self.assertTrue(public[2]["multi"])
        self.assertNotIn("multi", public[4])

    def test_check_answer(self):
        result = check_answer(QUESTIONS[1], ["C", "A"])
        self.assertTrue(result["correct"])
        self.assertEqual(result["answer"], ["A", "C"])
        self.assertEqual(result["expected"], "A, C")
        self.assertFalse(check_answer(QUESTIONS[0], "B")["correct"])
        self.assertEqual(check_answer(QUESTIONS[0], "A")["note"], "vì a")
        self.assertFalse(check_answer(QUESTIONS[2], "A")["graded"])

    def test_legacy_field_names(self):
        legacy = [
            {"id": "7", "q": "Q", "op": {"A": "x", "B": "y"}, "a": "B", "type": "mcq"},
            {"id": 8, "q": "S", "type": "short", "keyword": ["cơ sở", "động lực"]},
        ]
        self.assertIs(find_question(legacy, 7), legacy[0])
        self.assertIs(find_question(legacy, "8"), legacy[1])
        self.assertIsNone(find_question(legacy, 9))
        self.assertTrue(check_answer(legacy[0], "b")["correct"])
        self.assertTrue(check_answer(legacy[1], "là cơ sở và động lực")["correct"])
        self.assertNotIn("keyword", public_questions(legacy)[1])
        self.assertEqual(validate_questions(legacy), [])

    def test_validate_questions(self):
        issues = validate_questions(QUESTIONS + [
            {"id": 5, "q": "Q5", "opts": {"A": "x", "B": "x"}, "ans": "C"},
            {"id": 1, "q": "Q1", "opts": {"A": "a", "B": "b"}, "ans": "A", "type": "mcq"},
        ])
        text = "\n".join(issues)
        self.assertIn("Câu 3: chưa có đáp án", text)
        self.assertIn("Câu 5: có lựa chọn trùng nhau", text)
        self.assertIn("Câu 5: đáp án C không nằm", text)
        self.assertIn("trùng với câu 1", text)


if __name__ == "__main__":
    unittest.main()
