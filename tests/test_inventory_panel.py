from datetime import datetime, timezone
import gzip
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore


path = Path(__file__).resolve().parents[1] / "docs/examples/inventory/panel.py"
spec = importlib.util.spec_from_file_location("inventory_panel", path)
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)


class InventoryPanelTests(unittest.TestCase):
    def test_universe_precedes_panel_and_latest_report_wins_within_quarter(self):
        def filing(year, form, hour, cik="0000000001"):
            return dict(cik=cik, form=form, company="Name" + str(year), characters=10, period=None,
                        source=panel.SEC + "1/2/report.htm", accepted=datetime(year, 3, 31, hour, tzinfo=timezone.utc))

        rows = list(panel.select([filing(2020, "10-K", 9), filing(2021, "10-K", 17), filing(2021, "10-Q", 16),
                                  filing(2022, "10-Q", 11), filing(2020, "10-Q", 9, "0000000002")]))
        self.assertEqual(len(rows), 20)
        self.assertEqual((rows[0]["form"], rows[0]["company"]), ("10-K", "Name2020"))
        self.assertEqual(rows[4]["form"], "10-Q")
        self.assertNotIn("form", rows[1])
        self.assertEqual(rows[-1]["cutoff"], "2025-12-31")

    def test_screen_and_evidence_keep_utf8_offsets_and_leave_gaps_distinct(self):
        class Reader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                self.prompt = prompt
                return '{"value":"headwind","text":"Dealers cut orders.","passages":[1]}'

        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / "raw").mkdir()
        report = ("É" * 900 + " Lower sales as dealers reduced inventories.").encode()
        base = dict(cik="0000000001", company="Example", form="10-Q", period="2020-12-31")
        first = panel.screen(dict(base, filing="1/a/one", published="2021-02-01", cutoff="2021-03-31"), report)
        second = panel.screen(dict(base, filing="1/b/two", published="2021-05-01", cutoff="2021-06-30"),
                              b"Reduced our inventory. " + b"a" * 130 + b" Customer.")
        missing = dict(cik=base["cik"], company=base["company"], cutoff="2021-09-30")
        rows = [first, second, missing]
        self.assertEqual(first["stratum"], "hit")
        self.assertEqual(second["stratum"], "near")
        panel.cached(folder, first).write_bytes(gzip.compress(report))
        panel.build(folder, "main", rows)
        trial = folder / "main"
        self.assertEqual(next(panel.export(trial, rows))["status"], "pending")
        reader = Reader()
        self.assertEqual(panel.run(trial, reader), 0)
        self.assertIn("dealers reduced inventories", reader.prompt)
        data = list(panel.export(trial, rows))
        self.assertEqual([r["indicator"] for r in data], [1, 0, None])
        self.assertEqual([r["status"] for r in data], ["headwind", "no_match", "no_report"])
        self.assertEqual(json.loads(data[0]["citations"]), [list(first["ranges"][0])])
        with RecordStore(trial / "trial.sqlite") as db:
            self.assertEqual(len(db.list_features()), 1)
        first["sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "citation mismatch"):
            list(panel.export(trial, rows))


class InventoryAuditTests(unittest.TestCase):
    def setUp(self):
        loader = importlib.util.spec_from_file_location("inventory_score", path.with_name("score.py"))
        self.score = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(self.score)
        common = dict(cik="1", form="10-Q", period="", published="", cutoff="2021-03-31",
                      filing="1/2/f.htm", stratum="hit", sha256="hash", hits="1")
        self.plan = [dict(common, ranges=[[0, 10]])]
        self.row = dict(common, status="headwind", indicator="1", citations="[[0,10]]")
        self.audit = [dict(common, reference="headwind", start="2", end="10")]

    def test_agreement_excludes_unscreened_dates_and_counts_abstentions(self):
        missing = dict(cik="1", cutoff="2021-06-30")
        blank = dict.fromkeys(self.row, "") | missing | dict(status="no_report", citations="[]")
        unknown = dict(self.row, status="uncertain", indicator="", citations="[]")
        result = self.score.check(self.plan + [missing], [self.row, blank], self.audit, [unknown, blank])
        self.assertEqual(result["repeat"], {"headwind/uncertain": 1})
        self.assertEqual(result["evidence"]["with_reference"], 1)
        self.assertEqual(result["audit"]["hit/headwind"], {"headwind": 1})
        self.audit[0]["end"] = "11"
        result = self.score.check(self.plan, [self.row], self.audit, [self.row])
        self.assertEqual(result["evidence"]["with_reference"], 0)

    def test_rejects_different_inputs_missing_repeats_and_broken_evidence(self):
        for changes in (dict(sha256="changed"), dict(cutoff="later"), dict(citations="[[0,11]]"),
                        dict(status="pending"), dict(indicator="0"), dict(citations="[]")):
            with self.subTest(changes), self.assertRaises(ValueError):
                self.score.check(self.plan, [self.row], self.audit, [self.row | changes])
        for audit, repeat in (([], [self.row]), (self.audit, [])):
            with self.assertRaises(ValueError):
                self.score.check(self.plan, [self.row], audit, repeat)

    def test_usage_counts_earlier_attempts_only_after_completion(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        summary = folder / "summary.jsonl"
        usage = dict(calls=3, models=["fixture"], total_cost_usd=0.1, input_tokens=1, output_tokens=2,
                     cache_creation_input_tokens=3, cache_read_input_tokens=4, usage_limits=0, failed_calls=0)
        first = json.dumps(dict(elapsed=10, usage=usage, remaining=1))
        summary.write_text(first)
        with self.assertRaisesRegex(ValueError, "unfinished"):
            self.score.usage(folder)
        summary.write_text(first + "\n" + json.dumps(dict(elapsed=5, usage=usage, remaining=0)))
        totals = self.score.usage(folder)
        self.assertEqual((totals["calls"], totals["seconds"], totals["total_cost_usd"]), (6, 15, 0.2))
