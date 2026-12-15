from collections import Counter
from hashlib import sha256
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


folder = Path(__file__).resolve().parents[1] / "docs/examples/inventory"
with patch.object(sys, "path", [str(folder), *sys.path]), patch.dict(sys.modules):
    study = runpy.run_path(str(folder / "retrieval.py"))
    costs = runpy.run_path(str(folder / "efficiency.py"))


def reading(status="yes"):
    skip = status == "no_match"
    return dict(ranges=[] if skip else [[0, 4], [4, 7]],
                citations=[[0, 4], [4, 7]] if status in ("yes", "other") else [],
                status=status, calls=int(not skip), context_tokens=0 if skip else 3,
                reader_seconds=0 if skip else 4, reader_usd=0 if skip else 0.01,
                search_seconds=1, search_usd=0.002)


class FilingRetrievalTests(unittest.TestCase):
    def test_adjacent_passages_cover_a_quote_but_a_gap_does_not(self):
        ref = dict(reference="yes", start="1", end="6")
        self.assertTrue(study["covers"]([[0, 4], [4, 7]], ref))
        self.assertFalse(study["covers"]([[0, 4], [5, 7]], ref))

    def test_skips_and_abstentions_stay_in_denominator_and_charges_stay_separate(self):
        totals = Counter()
        for status in ("no_match", "yes", "uncertain"):
            study["count"](totals, reading(status), dict(reference="yes", start=2, end=5), False)
        study["count"](totals, reading("yes"), dict(reference="other"), True)
        study["count"](totals, reading("no_match"), None, True)
        self.assertEqual((totals["clear"], totals["agreed"], totals["other_flagged"]), (4, 1, 1))
        self.assertEqual((totals["positives"], totals["shown"], totals["cited"]), (3, 2, 1))
        self.assertEqual((totals["observations"], totals["calls"], totals["decided"]), (2, 1, 1))
        self.assertEqual((totals["reader_usd"], totals["search_usd"]), (0.01, 0.004))

    def test_invalid_passages_citations_and_charges(self):
        body = "€ abc".encode()
        study["check"](reading(), body)
        for change in (dict(citations=[]), dict(citations=[[2, 3]]), dict(citations=[[1, 6]]),
                       dict(status="no_match"), dict(reader_usd=-1), dict(search_seconds=float("nan")),
                       dict(context_tokens=0), dict(ranges=[[0, 8]]), dict(ranges=[[4, 7], [0, 4]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                study["check"](reading() | change, body)

    def test_reject_changed_or_incomplete_pairs(self):
        topic, path = "labor", "report"
        recipe = sha256((folder / "labor.json").read_bytes()).hexdigest()
        row = dict(sha256="digest", cutoff="2022-03-31", published="2022-02-28")
        methods = {m: reading("no_match") for m in study["METHODS"]}
        record = dict(topic=topic, filing=path, recipe=recipe, methods=methods,
                      sha256=row["sha256"], cutoff=row["cutoff"])
        compare = study["compare"]
        expected = {(topic, path): (row, None, True)}
        with patch.dict(compare.__globals__, cohort=lambda sample: expected.copy()), \
                patch.object(study["trial"], "source", return_value=b"unrelated"):
            self.assertEqual(compare(None, [record])["all"]["dense"]["observations"], 1)
            for records in ([], [record, record], [dict(record, methods={})], [dict(record, recipe="new")],
                            [dict(record, cutoff="2022-06-30")], [dict(record, sha256="changed")],
                            [dict(record, methods=dict(methods, lexical=reading()))]):
                with self.assertRaises(ValueError):
                    compare(None, records)


class ReadingCostTests(unittest.TestCase):
    def test_compact_request_keeps_the_question_and_disables_tools(self):
        reader = costs["CompactReader"]("claude")
        usage = {}
        with patch.object(reader, "_call", return_value="answer") as call:
            self.assertEqual(reader.answer_filing("Read this", cwd="folder", usage=usage, timeout=4), "answer")
        call.assert_called_once_with(
            ["claude", "-p", "Read this", "--output-format", "stream-json", "--verbose",
             "--tools", "", "--no-session-persistence", "--system-prompt", reader.system,
             "--strict-mcp-config", "--disable-slash-commands"], "folder", None, 4, usage)
        brief = costs["BriefReader"]("claude")
        with patch.object(brief, "_call") as short:
            brief.answer_filing("Read this", cwd="folder", usage=usage, timeout=4)
        args = [brief.system if s == reader.system else s for s in call.call_args.args[0]]
        self.assertIn("15 words", brief.system)
        short.assert_called_once_with(args + ["--effort", "low"], "folder", None, 4, usage)

    def test_score_mapping_preserves_order_handles_ties_and_clamps_extrapolation(self):
        fit = costs["score_map"]
        convert = fit([0, -4, 0, 2], [0.75, 0.25, 1, 0])
        self.assertEqual([convert(x) for x in (-9, -2, 0, 1, 2, 9)], [0, 0.25, 0.5, 0.75, 1, 1])
        with self.assertRaises(ValueError):
            convert(float("inf"))
        for scores, reference in (([], []), ([1, 1], [0, 1]), ([2, 3], [0]),
                                  ([0, 1], [1, 2]), ([0, float("nan")], [0, 1])):
            with self.assertRaises(ValueError):
                fit(scores, reference)

    def test_changes_separate_answer_variation_from_lost_agreement(self):
        changes = costs["changes"]
        yes, other, uncertain = reading(), reading("other"), reading("uncertain")
        self.assertEqual(changes(yes, uncertain, "yes")["lost_yes"], 1)
        self.assertEqual(changes(other, yes, "yes")["added_yes"], 1)
        self.assertEqual(changes(other, uncertain, "yes")["changed"], 1)
        self.assertEqual(changes(other, uncertain, "yes")["lost"], 0)
        self.assertEqual(changes(uncertain, other, "other")["gained"], 1)
        self.assertEqual(changes(uncertain, other, "other")["added_yes"], 0)

    def test_same_passages_and_shared_reading(self):
        original = dict(reading(), input_tokens=12, output_tokens=3)
        compact = dict(original, input_tokens=8)
        arms = dict(original=original, compact=compact, fast=compact, brief=compact, repeat=original)
        body = "€ abc".encode()
        costs["validate"](arms, body, True)
        changed = dict(compact, ranges=[[0, 7]])
        costs["validate"](dict(arms, fast=changed, brief=changed), body, True)
        for change in (dict(brief=changed), dict(compact=dict(compact, ranges=[[0, 7]])),
                       dict(repeat=dict(original, ranges=[[0, 7]])),
                       dict(fast=dict(compact, status="other")),
                       dict(fast=dict(compact, reader_usd=0)),
                       dict(original=dict(original, output_tokens=-1))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                costs["validate"](arms | change, body, True)
        with self.assertRaises(ValueError):
            costs["validate"](arms, body, False)

    def test_keep_calibration_and_repeatability_out_of_later_costs(self):
        compare = costs["compare"]
        topic = "labor"
        records, cohort = [], {}
        for i, day in enumerate(("2021-03-31", "2022-06-30")):
            path = f"report-{i}"
            row = dict(sha256=path, cutoff=day, published=day)
            ref = dict(reference="yes", start=1, end=6) if i == 0 else None
            cohort[topic, path] = (row, ref, True)
            original = dict(reading(), input_tokens=13, output_tokens=3)
            compact = dict(original, input_tokens=9)
            methods = dict(original=original, compact=compact, fast=compact, brief=compact)
            if ref:
                methods["repeat"] = dict(original, status="uncertain", citations=[])
            records.append(dict(row, topic=topic, filing=path, methods=methods,
                                recipe=sha256((folder / "labor.json").read_bytes()).hexdigest()))
        study_module = costs["retrieval"]
        with patch.object(study_module, "cohort", side_effect=lambda _: cohort.copy()), \
                patch.object(costs["trial"], "source", return_value=b"1234567"):
            result = compare(None, records)
            self.assertEqual(result["all"]["original_to_repeat"]["lost_yes"], 1)
            self.assertEqual(result["all"]["repeat"]["observations"], 0)
            self.assertEqual(result["all"]["fast"]["input_tokens"], 18)
            self.assertEqual(result["later"]["fast"]["input_tokens"], 9)
            for invalid in (records[:1], records * 2, [records[0], dict(records[1], cutoff="2020-06-30")]):
                with self.assertRaises(ValueError):
                    compare(None, invalid)
