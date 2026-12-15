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
