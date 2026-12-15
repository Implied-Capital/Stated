import csv
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


folder = Path(__file__).resolve().parents[1] / "docs/examples/inventory"


def load(name):
    spec = importlib.util.spec_from_file_location(name, folder / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with patch.dict(sys.modules, design=load("design"), panel=load("panel")):
    trial = load("trial")


class GeneratedPanelTests(unittest.TestCase):
    def test_frozen_recipes_parse_and_issuer_groups_stay_intact(self):
        for topic in ("destocking", "delays", "labor", "pricing", "demand"):
            recipe = json.loads((folder / f"{topic}.json").read_text(encoding="utf-8"))
            self.assertTrue(trial.design.compile_plan(recipe["plan"]))
        rows = [dict(cik=cik, ranges=[1] if cik == "a" else []) for cik in "baba"]
        self.assertEqual(list(trial.parts(rows, 2)), [[rows[1], rows[3]], [rows[0], rows[2]]])
        with self.assertRaises(ValueError):
            list(trial.parts(rows, 3))

    def test_replaces_earlier_screen_and_verifies_sources_and_instructions_on_resume(self):
        class Reader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                self.prompt = prompt
                return '{"value":"yes","text":"Cited.","passages":[1]}'

        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "raw").mkdir()
        output = root / "result"
        output.mkdir()
        plan = dict(instructions="Look for wage growth.", rules=[[["higher wages"]], [["wage growth"]]])
        anchors = trial.design.compile_plan(plan)
        body = ("É" * 730 + " Higher wages raised expenses.").encode()
        row = dict(cik="0000000001", company="Example", form="10-Q", period="2020-12-31",
                   filing="1/a/one", published="2021-02-01", cutoff="2021-03-31",
                   sha256=sha256(body).hexdigest(), ranges=[], stratum="background", hits=0)
        cached = trial.panel.cached(root, row)
        cached.write_bytes(gzip.compress(body))
        first = trial.screen_row(row, sample=root, anchors=anchors)
        self.assertEqual(first["stratum"], "hit")
        self.assertEqual(first["ranges"][0][0], 62)
        missing = dict(cik=row["cik"], company=row["company"], cutoff="2021-06-30")
        data = json.dumps(dict(key="wages", recipe=dict(plan=plan), rows=[first, missing])).encode()
        (output / "inputs.json").write_bytes(data)
        (output / "screen.json").write_text(json.dumps(dict(sha256=sha256(data).hexdigest())))
        reader = Reader()
        trial.read(root, output, reader, 1, 1)
        self.assertIn(plan["instructions"], reader.prompt)
        with (output / "panel.csv").open() as f:
            self.assertEqual([(r["status"], r["indicator"]) for r in csv.DictReader(f)],
                             [("yes", "1"), ("no_report", "")])
        (output / "inputs.json").write_bytes(data.replace(b"growth", b"cuts"))
        with self.assertRaisesRegex(ValueError, "changed"):
            trial.read(root, output, reader, 1, 1)
        cached.write_bytes(gzip.compress(b"different"))
        with self.assertRaisesRegex(ValueError, "source"):
            trial.screen_row(row, sample=root, anchors=anchors)


class ScreeningReferenceTests(unittest.TestCase):
    def test_review_sources_and_strata(self):
        from collections import Counter

        with (folder / "review.csv").open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        expected = {(topic, sample): count for topic in ("labor", "pricing", "delays", "demand")
                    for sample, count in (("enriched", 40), ("hit", 16), ("skip", 16))}
        self.assertEqual(Counter((r["topic"], r["sample"]) for r in rows), expected)
        self.assertEqual(len({(r["topic"], r["filing"]) for r in rows}), len(rows))
        for row in rows:
            self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$")
            if row["reference"] == "not_found":
                self.assertEqual((row["start"], row["end"]), ("", ""))
            else:
                self.assertIn(row["reference"], ("yes", "other", "unsure"))
                self.assertLess(0, int(row["end"]) - int(row["start"]))
