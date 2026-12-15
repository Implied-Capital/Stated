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


class TrialScoreTests(unittest.TestCase):
    def test_discussion_first_can_recover_a_late_passage_without_changing_the_screen(self):
        with patch.dict(sys.modules, trial=trial, score=load("score")):
            assess = load("assess")
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "raw").mkdir()
        recipe = dict(instructions="Read demand.", rules=[[["demand"]], [["sales"]]])
        text = ("demand " + "é" * 2100 + "\n") * 31
        text += "## Item 2. Management's discussion\n" + " " * 800 + "sales fell\n" + " " * 900 + "\n# Item 3\n"
        body = text.encode()
        source = dict(filing="1/abc/doc", form="10-Q", sha256=sha256(body).hexdigest())
        trial.panel.cached(root, source).write_bytes(gzip.compress(body))
        row = trial.screen_row(source, sample=root, anchors=trial.design.compile_plan(recipe))
        frozen = json.loads(json.dumps([row]))
        start = body.index(b"sales fell")
        ref = dict(source, reference="yes", start=start, end=start + 10)
        self.assertEqual(assess.diagnose(root, frozen, recipe, [ref]),
                         dict(first_4=0, first_8=0, all_matches=1, discussion_4=1, discussion_8=1))
        self.assertEqual(frozen[0]["ranges"], [list(span) for span in row["ranges"]])
        spans = [[0, 10], [start, start + 10], [len(body) - 5, len(body)]]
        self.assertEqual(trial.discussion_first(body, "10-K", spans), spans)
        self.assertEqual(trial.discussion_first(body, "10-Q", spans), [spans[1], spans[0], spans[2]])
        selected = trial.screen_row(source, sample=root, anchors=trial.design.compile_plan(recipe), discussion=True)
        self.assertEqual(selected["ranges"][:7], row["ranges"][:7])
        self.assertTrue(assess.contains(selected["ranges"], ref))
        self.assertEqual(len(selected["ranges"]), 8)
        frozen[0]["ranges"].pop()
        with self.assertRaisesRegex(ValueError, "different matches"):
            assess.diagnose(root, frozen, recipe, [ref])

    def test_selection_reference_capture_and_decisions_are_separate(self):
        with patch.dict(sys.modules, trial=trial, score=load("score")):
            assess = load("assess")
        plan, rows, refs = [], [], []
        for i, (label, status, indicator) in enumerate([
            ("yes", "yes", "1"), ("yes", "uncertain", ""), ("yes", "no_match", "0"),
            ("other", "yes", "1"), ("other", "other", "0"), ("unsure", "yes", "1")
        ]):
            common = dict(cik=str(i), cutoff="2022-06-30", published="2022-05-11", period="", form="10-Q",
                          filing=f"{i}/a/b", sha256="hash", stratum="skip" if status == "no_match" else "hit",
                          hits="0" if status == "no_match" else "1")
            plan.append(dict(common, ranges=[] if status == "no_match" else [[0, 100]]))
            rows.append(dict(common, status=status, indicator=indicator,
                             citations="[[0,100]]" if status in ("yes", "other") else "[]"))
            refs.append(dict(common, sample="test", reference=label, start="30", end="110" if not i else "50"))
        totals = assess.measure(plan, rows, refs)["review"]
        self.assertEqual(totals, dict(positives=3, selected=2, in_passages=1, identified=1, cited=0,
                                      clear_selected=4, agreed=2, abstained=1))
        refs[0]["sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "different source"):
            assess.measure(plan, rows, refs)

    def test_known_prior_period_is_corrected_only_in_comparison(self):
        with patch.dict(sys.modules, trial=trial, score=load("score")):
            assess = load("assess")
        references = list(assess.references("destocking"))
        self.assertEqual(len(references), 160)
        self.assertEqual(sum(r["reference"] == "yes" for r in references), 21)
        self.assertEqual(next(r["reference"] for r in references if r["filing"] == assess.PRIOR), "other")


with patch.dict(sys.modules, trial=trial, design=trial.design, panel=trial.panel, score=load("score")):
    calibrate = load("calibrate")


class CalibrationTests(unittest.TestCase):
    def test_only_pilot_companies_reach_the_designer_and_first_revision_is_frozen(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "raw").mkdir()
        rows = []
        for i in range(51):
            source = dict(cik=f"{i:010}", company=f"Company {i}", cutoff="2021-03-31")
            if i in (0, 1, 50):
                body = [b"Higher wages.", b"Merit pay rose.", b"Never disclose this."][min(i, 2)]
                source.update(filing=f"1/{i}/doc", published="2021-02-01", form="10-Q",
                              period="2020-12-31", sha256=sha256(body).hexdigest(), ranges=[], hits=0)
                if i != 50:
                    trial.panel.cached(root, source).write_bytes(gzip.compress(body))
            rows.append(source)

        old = dict(instructions="Look for wage growth.", rules=[[["wages"]], [["salary"]]])
        new = dict(old, rules=[[["wages"]], [["merit pay"]]])
        initial = dict(question="Wage pressure?", plan=old)

        class Reader:
            name = "fixture"
            requests = []

            def answer(self, prompt, **kwargs):
                if "Design a screened filing feature" in prompt:
                    self.requests.append(prompt)
                    return json.dumps(new)
                return '{"value":"yes","text":"Cited.","passages":[1]}'

        reader = Reader()
        out = root / "trial"
        with patch.object(trial.panel, "frozen", return_value=rows):
            result = calibrate.calibrate(root, out, "wages", initial, reader, 1)
        self.assertEqual(len(reader.requests), 2)
        self.assertNotIn("Merit pay rose.", reader.requests[0])
        self.assertIn("Merit pay rose.", reader.requests[1])
        self.assertIn("Higher wages.", reader.requests[1])
        self.assertEqual(result["before"]["hits"], 1)
        self.assertEqual(result["after"]["hits"], 2)
        self.assertEqual(result["after"]["statuses"], {"yes": 2})
        self.assertIsNone(result["after"]["projected_reading_usd_10000"])
        self.assertEqual(result["extra"], 1)
        self.assertEqual(json.loads((out / "revised.json").read_text()), dict(initial, plan=new, discussion=True))
        self.assertEqual(calibrate.split(rows + [rows[0]])[1], rows[50:])

    def test_match_readings_to_reports_after_runner_groups_by_issuer(self):
        class EmptyReader:
            name = "fixture"

            def answer(self, prompt, **kwargs):
                raise AssertionError("no reports should be read")

        root = Path(self.enterContext(TemporaryDirectory()))
        rows = [dict(cik=cik, company=cik, cutoff=date) for cik, date in
                [("A", "2021-03-31"), ("B", "2021-03-31"), ("A", "2021-06-30")]]
        recipe = dict(plan=dict(instructions="Read."))
        data, _ = calibrate.read(root, root / "out", "value", recipe, rows, EmptyReader(), 1)
        self.assertEqual([(r["cik"], r["cutoff"]) for r in data], [(r["cik"], r["cutoff"]) for r in rows])
        reordered_keys = [dict(reversed(list(r.items()))) for r in rows]
        self.assertEqual(calibrate.read(root, root / "out", "value", recipe, reordered_keys, None, 1)[0], data)
        with self.assertRaisesRegex(ValueError, "different pilot inputs"):
            calibrate.read(root, root / "out", "value", recipe, rows[::-1], None, 1)

    def test_empty_pilot_is_not_a_zero_cost_estimate(self):
        plan = dict(instructions="Look for outages.", rules=[[["outage"]], [["blackout"]]])
        stats, _, _ = calibrate.pilot(None, None, None, dict(plan=plan), [], None, 1)
        self.assertIsNone(stats["projected_reading_usd_10000"])
        self.assertEqual(stats["sampled"], 0)


with patch.dict(sys.modules, calibrate=calibrate,
                score=calibrate.score, trial=trial):
    sys.modules["assess"] = load("assess")
    holdout = load("holdout")


class HoldoutTests(unittest.TestCase):
    def test_measurement_sample_excludes_pilot_and_is_independent_of_rules_and_labels(self):
        rows = [dict(cik=str(i // 2), filing=str(i), ranges=[]) for i in range(1000)]
        cases = [dict(filing=str(i)) for i in (0, 99, 102, 891)]
        pool, measured, refs, subset = holdout.cohorts(rows, cases)
        self.assertEqual(len(pool), 900)
        self.assertEqual(len(measured), 512)
        self.assertEqual(refs, cases[2:])
        self.assertEqual({p["filing"] for p in subset}, measured | {"102", "891"})
        changed = [dict(r, ranges=[[1, 2]]) for r in rows]
        self.assertEqual(holdout.cohorts(changed, [])[1], measured)

    def test_charges_use_company_and_cutoff_and_include_retries(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        reports = [dict(cik=cik, cutoff="2022-03-31", filing=cik, ranges=[[0, 5]]) for cik in "ab"]
        for i in range(2):
            part = folder / str(i)
            part.mkdir()
            (part / "ids.json").write_text(json.dumps(dict(subjects={"ab"[i]: "a-local-id"})))
            entries = [dict(subject_id="a-local-id", date=day, calls=[dict(total_cost_usd=cost)])
                       for day, cost in [("2021-03-31", 10), ("2022-03-31", i + 1), ("2022-03-31", 2)]]
            (part / "readings.jsonl").write_text("".join(json.dumps(r) + "\n" for r in entries))
        self.assertEqual(holdout.charges(folder, 2, reports), dict(calls=4, usd=7))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            holdout.charges(folder, 1, reports)
