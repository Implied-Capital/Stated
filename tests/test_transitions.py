from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated.feature_runs import run_features


class TransitionTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "docs/examples/pay-ratio"
        with patch.object(sys, "path", [str(path), *sys.path]), patch.dict(sys.modules):
            self.study = runpy.run_path(str(path / "transitions.py"))

    def test_three_annual_proxies_per_company(self):
        groups = self.study["cases"]()
        self.assertEqual(len(groups), 30)
        self.assertEqual(len({r["filing"] for rows in groups for r in rows}), 90)
        for rows in groups:
            self.assertEqual(len({r["filing"].split("/")[0] for r in rows}), 1)
            for row, year in zip(rows, (2024, 2025, 2026), strict=True):
                self.assertTrue(f"{year}-01" <= row["published"] < f"{year}-07")
                self.assertIn(row["expected"], self.study["ROLES"] + [""])
                self.assertLess(int(row["start"]), int(row["end"]))

    def test_joint_and_reused_readings_count_each_comparison_once(self):
        class Reader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                value = next(self.answers)
                return json.dumps(dict(value=value, text="Grant terms", passages=[1] if single else [1, 2]))

        for single in (False, True):
            study = self.study
            folder = Path(self.enterContext(TemporaryDirectory())) / "trial"
            roles = ["component", "modifier", None]
            bodies, rows = {}, []
            for year, role in enumerate(roles, 2024):
                filing = f"1/{year}/proxy.htm"
                body = bodies[filing] = f"FY{year - 1} terms — {role}".encode()
                rows.append(dict(company="Example", filing=filing, published=f"{year}-05-01", expected=role,
                                 sha256=sha256(body).hexdigest(), start=0, end=len(body)))
            study["prepare"](folder, [rows], single, bodies.get)
            subjects = (folder / "subjects.txt").read_text().splitlines()
            key = study["incentives"].KEY if single else study["DEFINITION"]["key"]
            reader = Reader()
            reader.answers = iter(roles if single else ["component_to_modifier", None])
            for year in (2025, 2026):
                run_features(folder / "trial.sqlite", key, subjects, harness=reader, end=f"{year}-06-30",
                             reading="filing" if single else "pair")
                report = study["score"](folder, [rows], single)
                self.assertEqual(report["results"][0]["readings"], roles[:2] if single else ["component_to_modifier"])
                self.assertEqual(report["exact_with_both_ranges"], 1)
                self.assertEqual(report["by_group"]["changed"], {"exact": 1})
                self.assertEqual(report["by_group"]["unknown"], {"pending" if year == 2025 else "correct_unknown": 1})
            rows[0]["sha256"] = "wrong"
            with self.assertRaisesRegex(ValueError, "unexpected source"):
                study["score"](folder, [rows], single)
