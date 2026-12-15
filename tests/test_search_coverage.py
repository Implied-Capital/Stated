from pathlib import Path
import runpy
import unittest


coverage = runpy.run_path(str(Path(__file__).resolve().parents[1] / "docs/examples/search/evidence.py"))


class SearchCoverageTests(unittest.TestCase):
    def setUp(self):
        self.raw = coverage["page_bytes"]("  €m    2022 \n\n  Sales   40   \n")
        self.full = coverage["span"]("report", 1, self.raw, 0, len(self.raw))
        self.second = coverage["span"]("report", 2, b"Cost  30", 0, 8)
        self.pages = {
            ("report", 1): (self.full[2], len(self.raw), {"headers": [(0, 10)], "inputs": [(11, 20)]}),
            ("report", 2): (self.second[2], 8, {"inputs": [(0, 8)]}),
        }

    def test_variable_boundaries_and_duplicates(self):
        self.assertEqual(self.raw, "€m  2022\nSales  40".encode())
        left = coverage["span"]("report", 1, self.raw, 0, 15)
        for start in (14, 15):
            right = coverage["span"]("report", 1, self.raw, start, len(self.raw))
            result = coverage["score"](self.pages, [right, self.second, left, right])
            self.assertTrue(result["complete"])
            self.assertEqual(result, coverage["score"](self.pages, [self.full, self.second]))

    def test_one_missing_byte_despite_both_pages_and_a_duplicate_disclosure(self):
        left = coverage["span"]("report", 1, self.raw, 0, 15)
        right = coverage["span"]("report", 1, self.raw, 16, len(self.raw))
        wrong = ["other", *self.full[1:]]
        result = coverage["score"](self.pages, [left, left, right, self.second, wrong])
        self.assertTrue(result["all_pages"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing"], [["report", 1, "inputs", 11, 20]])

    def test_source_mismatch_and_utf8_boundaries(self):
        with self.assertRaises(UnicodeDecodeError):
            coverage["span"]("report", 1, self.raw, 1, 5)
        for span in (coverage["span"]("report", 1, b"changed", 0, 7),
                     [*self.full[:4], 100], [*self.full[:3], -1, 20]):
            with self.assertRaises(ValueError):
                coverage["score"](self.pages, [span])

    def test_budget_charges_repetition_and_includes_empty_results(self):
        questions = {"a": self.pages, "b": self.pages}
        run = dict(question_id="a", tokens=21, spans=[self.second, self.full, self.full])
        empty = dict(question_id="b", tokens=0, spans=[])
        result = coverage["evaluate"](questions, [run, empty], 21)
        self.assertEqual((result["questions"], result["complete"], result["tokens"]), (2, 1, 21))
        for runs, cap in (([run], 21), ([run, run], 21), ([run, empty], 20), ([dict(run, tokens=0), empty], 21)):
            with self.assertRaises(ValueError):
                coverage["evaluate"](questions, runs, cap)

    def test_frozen_annotations(self):
        questions = coverage["annotations"]()
        self.assertEqual(len(questions), 23)
        for pages in questions.values():
            self.assertEqual(len(pages), 2)
            spans = []
            for (doc, page), (digest, size, fields) in pages.items():
                self.assertTrue(fields["headers"] and fields["inputs"])
                for ranges in fields.values():
                    for start, end in ranges:
                        self.assertTrue(0 <= start < end <= size)
                        spans.append([doc, page, digest, start, end])
            self.assertTrue(coverage["score"](pages, spans)["complete"])
            self.assertFalse(coverage["score"](pages, spans[1:])["complete"])
