from hashlib import sha256
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated.feature_runs import run_features


class PayRatioTests(unittest.TestCase):
    def setUp(self):
        self.b = runpy.run_path(str(Path(__file__).resolve().parents[1] / "docs/examples/pay-ratio/benchmark.py"))

    def test_reference_set_is_pinned_and_includes_unknowns(self):
        first = self.b["cases"]()
        holdout = self.b["cases"](holdout=True)
        self.assertEqual((len(first), len(holdout)), (150, 150))
        self.assertEqual(len({r["filing"].split("/")[0] for r in first + holdout}), 300)
        self.assertEqual(sum(not r["expected"] for r in first), 8)
        self.assertEqual(sum(not r["expected"] for r in holdout), 10)
        for r in first + holdout:
            self.assertLessEqual(r["published"][:10], self.b["DAY"])
            self.assertRegex(r["sha256"], r"^[a-f0-9]{64}$")
            if r["expected"]:
                self.assertLess(int(r["start"]), int(r["end"]))

    def test_distinguish_missing_evidence_wrong_numbers_and_abstentions(self):
        classify, covers = self.b["classify"], self.b["covers"]
        self.assertEqual(classify(None, None), "correct_unknown")
        self.assertEqual(classify(None, 0), "false_positive")
        self.assertEqual(classify(11, None), "abstained")
        self.assertEqual(classify(11, 11.2), "wrong_number")
        self.assertTrue(covers(20, 30, [(25, 34), (15, 25)]))
        self.assertFalse(covers(20, 30, [(15, 25), (26, 34)]))

    def test_score_only_the_pinned_source_and_keep_unfinished_dates_in_the_denominator(self):
        class Reader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                return '{"value": 42, "text": "Annual pay ratio.", "passages": [1]}'

        folder = Path(self.enterContext(TemporaryDirectory())) / "trial"
        body = "Résumé. CEO pay ratio 42 to 1.".encode()
        start = body.index(b"42")
        rows = [dict(company="Example", filing="12/345/form.htm", published="2026-03-01", expected="42",
                     sha256=sha256(body).hexdigest(), start=start, end=start + 7)]
        prepare, score = self.b["prepare"], self.b["score"]
        with patch.dict(prepare.__globals__, cases=lambda holdout: rows):
            prepare(folder, fetch=lambda _: body)
            self.assertEqual(score(folder)["counts"], {"pending": 1})
            run_features(folder / "trial.sqlite", self.b["KEY"], (folder / "subjects.txt").read_text().splitlines(),
                         harness=Reader(), reading="single", end=self.b["DAY"])
            self.assertEqual(score(folder)["exact_with_reference"], 1)
            rows[0]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "wrong source"):
                score(folder)
            with self.assertRaisesRegex(ValueError, "Markdown changed"):
                prepare(folder.with_name("changed"), fetch=lambda _: body)
