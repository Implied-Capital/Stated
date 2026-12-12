import csv
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.answers import check_answer


EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


class ExampleTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"STATED_FETCH": "0", "STATED_SERVICE": "0"}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.example = runpy.run_path(str(EXAMPLES / "feature-run" / "example.py"))

    def test_stop_resume_and_export_daily_readings(self):
        replay = self.example["replay"]
        self.assertEqual(replay(self.folder, limit=1), {"requests": 1, "pending": 23, "readings": 1, "checks": 3})
        self.assertEqual(replay(self.folder), {"requests": 5, "pending": 0, "readings": 5, "checks": 22})
        with RecordStore(self.folder / "research.sqlite", read_only=True) as db:
            original = db.feature_values("employees")
            self.assertEqual(replay(self.folder), {"requests": 0, "pending": 0, "readings": 5, "checks": 22})
            self.assertEqual(db.feature_values("employees"), original)
            for row in original.values:
                passage, = row["evidence"]
                self.assertIn(passage["quote"], db.read_source_text(passage["source_id"]))
            table = db.feature_table(["employees", "hundreds"], start="2024-03-31", end="2026-03-31")
            self.assertEqual(len(table.rows), 2193)
            larch = {row[2]: row for row in table.rows if row[1] == "Larch Mills"}
            self.assertEqual(larch["2024-06-30"][3:7], (120, "2024-03-31", "2024-06-30", "2024-03-15T13:00:00Z"))
            self.assertEqual(larch["2025-03-31"][7], 1.45)

    def test_frozen_replay_cannot_write_to_the_live_workspace(self):
        self.example["prepare"](self.folder)
        with self.assertRaisesRegex(ValueError, "separate folder"):
            self.example["replay"](self.folder)
        with RecordStore(self.folder / "research.sqlite", read_only=True) as db:
            self.assertEqual(db.feature_values("employees").values, ())

    def test_historical_panel_and_checked_ask(self):
        scripts = EXAMPLES / "feature-run"
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            advanced = runpy.run_path(str(scripts / "advanced.py"))
        folder = self.folder / "panel"
        answer = advanced["main"](folder)
        with self.assertRaises(FileExistsError):
            advanced["main"](folder)
        with (folder / "coverage.csv").open(encoding="utf-8") as report:
            coverage = list(csv.DictReader(report))
        self.assertEqual([int(row["eligible"]) for row in coverage], [2, 2, 3, 3, 3, 3, 3, 2, 2])
        self.assertEqual([int(row["missing"]) for row in coverage], [1, 1, 1, 1, 0, 0, 0, 0, 0])
        self.assertEqual(coverage[3]["max_days_since_headcount_check"], "2")
        self.assertTrue(all(row["precise_times"] == row["covered"] for row in coverage))
        with (folder / "panel.csv").open(encoding="utf-8") as data:
            rows = {(row["date"], row["security_id"]): row for row in csv.DictReader(data)}
        self.assertEqual(len(rows), 23)
        self.assertNotIn(("2024-07-01", "B"), rows)
        self.assertNotIn(("2026-01-02", "H"), rows)
        self.assertEqual(rows["2024-10-01", "H"]["hours_per_person"], "")
        self.assertEqual(float(rows["2025-04-01", "H"]["hours_per_person"]), 0)
        larch = rows["2025-04-01", "L"]
        self.assertEqual(larch["hours_per_person_available"], "2025-03-31T16:00:00Z")
        self.assertEqual(float(rows["2026-04-01", "L"]["hours_per_person"]), 12)
        self.assertEqual(json.loads((folder / "answer.json").read_bytes()), answer)
        self.assertEqual({item.get("quote") for item in answer["sources"]},
                         {None, "issuer-1,2024,1450", "At year end, Larch Mills employed 145 people."})
        part, = answer["blocks"][0]["rows"][0]["parts"]
        self.assertEqual(part["value"], 10)
        self.assertEqual(part["record"], answer["sources"][-1]["record"])
        path = folder / "research.sqlite"
        with RecordStore(path, read_only=True) as db:
            later = db.feature_values("hours_per_person", entity_id=larch["subject_id"]).values[-1]
        with RecordStore(path, as_of="2025-04-01", read_only=True) as db:
            draft = {"title": "Training", "body": "See [1].", "sources": [{"record": later["id"]}]}
            self.assertFalse(check_answer(db, draft).ok)
            draft["sources"] = [{"record": answer["sources"][0]["record"], "quote": "A fabricated sentence."}]
            self.assertFalse(check_answer(db, draft).ok)


class RiskExampleTests(unittest.TestCase):
    def test_offline_factor_and_risk_comparison(self):
        try:
            import numpy
        except ImportError:
            self.skipTest("install the risk extra")
        folder = Path(self.enterContext(TemporaryDirectory())) / "market"
        example = runpy.run_path(str(EXAMPLES / "risk" / "example.py"))
        with patch("socket.socket.connect", side_effect=AssertionError):
            trial, report = example["main"](folder)
        with self.assertRaises(FileExistsError):
            example["main"](folder)
        summary = json.loads((report / "summary.json").read_bytes())
        self.assertEqual(len(summary["dates"]), 122)
        first = json.loads((trial / "diagnostics.json").read_bytes())[0]
        self.assertAlmostEqual(first["fit"]["factor_return"], 0.013)
        self.assertEqual(first["fit"]["used"], 32)
        for horizon, days in (("1", 81), ("21", 61)):
            for family, count in (("securities", 32), ("portfolios", 2)):
                result = summary["scores"][horizon][family]
                self.assertEqual(result["candidate_minus_baseline"]["paired"], days * count)
                expected = {("1", "securities"): -.017730, ("1", "portfolios"): .012721,
                            ("21", "securities"): -.009117, ("21", "portfolios"): -.004521}
                self.assertAlmostEqual(result["candidate_minus_baseline"]["mean_diff"],
                                       expected[horizon, family], delta=2e-6)
        day = summary["evaluation"]["first_close"]
        checks = summary["scores"]["1"]["portfolios"]["tails"]
        self.assertEqual([row["breaches"] for row in checks], [1, 1, 0, 0])
        self.assertTrue(all(row["paired"] == row["prior"] == 81 for row in checks))
        monthly = summary["scores"]["21"]["portfolios"]["tails"]
        self.assertTrue(all(row["overlap"]["offsets"] == 21 for row in monthly))
        self.assertTrue(all(row["overlap"]["groups"] <= row["breaches"] for row in monthly))
        last = json.loads((report / f"{summary['dates'][-1]}-21.json").read_bytes())
        self.assertGreater(last["portfolio_risk"]["candidate"]["spread"]["var_es"]["99"][0], 0)
        self.assertNotIn("breaches", last["portfolio_risk"]["candidate"]["spread"])
        readings = json.loads((report / f"{day}-1.json").read_bytes())["candidate"]["diagnostics"]["readings"]
        with RecordStore(folder / "research.sqlite", read_only=True) as db:
            self.assertTrue(db.read(readings["industry:Power"]["S00"]).attributes["citations"])
        moves = json.loads((report / f"{day}-moves.json").read_bytes())["attribution"]
        for row in moves.values():
            self.assertAlmostEqual(sum(row["contributions"].values()), row["return"])

        from stated.risk.map import generate
        output = folder / "risk-map"
        index = json.loads((output / "index.json").read_bytes())
        self.assertEqual(len(index["dates"]), 3)
        self.assertEqual(index["companies"][0][0], "S00")
        self.assertEqual(len(list(output.glob("mix-*.json"))), 16)
        reports = json.loads((output / "mix-00.json").read_bytes())
        self.assertEqual(set(reports), {"0", "16"})
        self.assertEqual(sum(line[1] for line in reports["0"][0][1]), 100)
        self.assertIn("Issuer 0", reports["0"][0][1][0][2])
        for day in index["dates"]:
            data = json.loads((output / f"{day}.json").read_bytes())
            self.assertEqual(data["date"], day)
            self.assertEqual(len(data["nodes"]), 32)
            self.assertTrue(data["links"])
            for i, x, y, cap, vol, own in data["nodes"]:
                self.assertLessEqual(max(abs(x), abs(y)), 1000)
                self.assertTrue(0 <= own <= 100 and vol > 0 and cap > 0)
            for i, j, industry, style, mix, deal, other, overlap, common in data["links"]:
                self.assertTrue(0 <= i < j < 32)
                self.assertEqual((industry, deal, common), (0, 0, 2))
                self.assertTrue(0 <= overlap <= 100 and other >= 0 and style + mix + other > 0)
        metadata = json.loads((folder / "display.json").read_bytes())
        with self.assertRaises(FileExistsError):
            generate(report, metadata, output)
        metadata["companies"]["S00"]["as_of"] = "2026-01-01"
        with self.assertRaisesRegex(ValueError, "future company facts"):
            generate(report, metadata, folder / "failed")
        self.assertFalse((folder / "failed").exists())
