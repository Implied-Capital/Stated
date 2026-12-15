from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from stated import Feature, LayerWriter, RecordStore


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class PythonFeatureTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "research.sqlite"
        self.first, self.second = str(uuid4()), str(uuid4())
        base = LayerWriter(self.path, name="base", version="test", author_id="loader")
        for entity, cik in ((self.first, "0000000001"), (self.second, "0000000002")):
            base.entity(entity, "Company " + cik[-1], {"cik": cik})
        for company, filed, labels, text in (
                (self.first, "2024-03-15", ["ABC", "ABC.B"], "We raised prices by €5."),
                (self.first, "2024-06-01", ["DEF"], "Prices were unchanged."),
                (self.second, "2024-06-16", ["ABC"], "Prices rose by 1%."),
                (self.second, "2025-03-01", ["DEF"], "Another firm used the same symbol.")):
            base.source(str(uuid4()), "Quarterly report", text, about=[company],
                        attributes={"form": "10-Q", "tickers": labels, "published": filed + "T14:00:00Z"})
        base.seal()
        with RecordStore(self.path) as store:
            store.start_own_layer("fund")
        self.feature = Feature("raised", "Did prices rise?", bool, db=self.path)
        self.reader = self.enterContext(patch("stated.harness.ClaudeCode.answer_filing"))
        self.yes = json.dumps({"value": True, "passages": [1], "text": "Higher prices."})
        self.reader.return_value = self.yes

    def test_preview_checks_evidence_and_never_persists_a_draft(self):
        self.reader.side_effect = [self.yes.replace("[1]", "[2]"), self.yes]
        sample = self.feature.preview(["abc", "ABC.B"], as_of="2024-03-31")
        self.assertEqual(sample.attrs["usage"]["calls"], 2)
        self.assertEqual(sample.raised.tolist(), [True])
        self.assertEqual(sample.cik.tolist(), ["0000000001"])
        citation, = sample.evidence.iloc[0]
        self.assertEqual(citation["quote"], "We raised prices by €5.")
        self.assertEqual(citation["end_byte"], len(citation["quote"].encode()))
        with RecordStore(self.path) as store:
            self.assertEqual(store.list_features(), ())

    def test_resolve_symbols_at_the_cutoff_before_spending(self):
        for tickers, day in ((["ABC", "DEF"], "2024-03-31"), (["DEF"], "2025-03-31")):
            with self.assertRaisesRegex(ValueError, "DEF matched"):
                self.feature.preview(tickers, as_of=day)
        self.reader.assert_not_called()
        self.assertEqual(self.feature.preview("ABC", as_of="2024-06-30").cik.tolist(), ["0000000002"])

    def test_unknown_without_a_document_keeps_its_type(self):
        sample = self.feature.preview(ciks=[2], as_of="2024-03-31")
        self.assertTrue(sample.raised.isna().all())
        self.assertEqual(str(sample.raised.dtype), "boolean")
        self.assertEqual(sample.evidence.tolist(), [[]])
        self.reader.assert_not_called()

    def test_bad_citation_fails_after_one_retry(self):
        self.reader.return_value = self.yes.replace("[1]", "[9]")
        with self.assertRaisesRegex(ValueError, "outside the excerpt"):
            self.feature.preview(ciks="1", as_of="2024-03-31")
        self.assertEqual(self.reader.call_count, 2)

    def test_input_checks_and_first_use(self):
        for key, kind in (("date", bool), ("invalid name", int), ("status", str), ("price", list)):
            with self.assertRaises(ValueError):
                Feature(key, "Question?", kind)
        with patch("stated.pull.start_from_catalog", side_effect=RuntimeError("offline")) as start, \
                patch.dict("os.environ", STATED_DB=str(self.path.parent / "new.sqlite")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                Feature("size", "What size?", str, categories=["big", "small"]).preview(["ABC"])
            start.assert_called_once()
        self.reader.assert_not_called()
