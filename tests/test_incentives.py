from hashlib import sha256
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated.feature_runs import run_features


class IncentiveTests(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).resolve().parents[1] / "docs/examples/pay-ratio"
        with patch.object(sys, "path", [str(folder), *sys.path]), patch.dict(sys.modules):
            self.study = runpy.run_path(str(folder / "incentives.py"))

    def test_pinned_roles_supersede_pay_ratio_labels_and_review_is_separate(self):
        cases = self.study["cases"]
        filings = set()
        for holdout in (False, True):
            original = cases(holdout)
            reviewed = cases(holdout, reviewed=True)
            self.assertEqual(len(original), 30)
            self.assertEqual([r["sample"] for r in original], ["base"] * 24 + ["challenge"] * 6)
            self.assertEqual(sum(not r["expected"] for r in original), 1)
            self.assertEqual(sum(not r["expected"] for r in reviewed), 2)
            for a, b in zip(original, reviewed, strict=True):
                self.assertEqual(a["filing"], b["filing"])
                self.assertEqual(a["sha256"], b["sha256"])
                filings.add(a["filing"])
                for row in (a, b):
                    self.assertIn(row["expected"], ["", "component", "neither", "modifier"])
                    self.assertLess(int(row["start"]), int(row["end"]))
            self.assertEqual(original, cases(holdout))
        self.assertEqual(len(filings), 60)

    def test_later_study_includes_every_july_to_november_proxy_once(self):
        source = self.study["benchmark"]
        late = self.study["later_cases"]()
        self.assertEqual(len(late), 33)
        self.assertEqual({r["filing"] for r in late},
                         {r["filing"] for r in source.cases() + source.cases(True)
                          if "2026-07" <= r["published"] < "2026-12"})
        earlier = self.study["cases"]() + self.study["cases"](holdout=True)
        self.assertFalse({r["filing"] for r in earlier} & {r["filing"] for r in late})
        for row in late:
            self.assertIn(row["expected"], ["", "component", "neither", "modifier"])
            self.assertIn(row["fiscal_year"], ["FY2025", "FY2026", ""])
            self.assertLess(int(row["start"]), int(row["end"]))

    def test_a_short_fiscal_label_can_match_the_year_but_missing_and_wrong_periods_cannot(self):
        rows = [dict(sample="later", fiscal_year=year) for year in ["FY2026"] * 6 + [""]]
        values = [("FY26", "exact"), ("FY 2026", "exact"), ("FY2026", "correct_unknown"), ("FY2025", "exact"),
                  ("FY2026", "wrong_category"), (None, "pending"), (None, "correct_unknown")]
        results = [dict(period=year, status=status) for year, status in values]
        with patch.object(self.study["benchmark"], "score_trial", return_value={"results": results}):
            report = self.study["score"](None, rows)
        self.assertEqual(report["dated"], 6)
        self.assertEqual(report["exact_period_labels"], 2)
        self.assertEqual(report["period_matches"], 4)
        self.assertEqual(report["matches_with_period"], 3)
        self.assertNotIn("period_matches", results[-1])

    def test_category_mismatch_differs_from_unknown_even_with_the_right_citation(self):
        class Reader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                return '{"value":"modifier","period":"FY2025","text":"TSR changes payout.","passages":[1]}'

        study = self.study
        folder = Path(self.enterContext(TemporaryDirectory())) / "trial"
        body = b"FY2025 awards. Relative TSR carries a weight of 50%."
        rows = [dict(company="Example", filing="1/2/example.htm", published="2026-05-01", sample="challenge",
                     expected="component", sha256=sha256(body).hexdigest(), start=15, end=len(body))]
        study["benchmark"].prepare_trial(folder, rows, study["DEFINITION"], fetch=lambda _: body)
        subjects = (folder / "subjects.txt").read_text().splitlines()
        run_features(folder / "trial.sqlite", study["KEY"], subjects, harness=Reader(), reading="single",
                     end=study["benchmark"].DAY)
        report = study["score"](folder, rows)
        self.assertEqual(report["by_sample"]["challenge"], {"wrong_category": 1})
        self.assertTrue(report["results"][0]["reference_cited"])
        self.assertEqual(report["results"][0]["period"], "FY2025")
        self.assertEqual(report["exact_with_reference"], 0)
        with self.assertRaisesRegex(ValueError, "different instructions"):
            study["score"](folder, rows, study["CHECKED"])
        rows[0]["expected"] = ""
        self.assertEqual(study["score"](folder, rows)["counts"], {"false_positive": 1})
