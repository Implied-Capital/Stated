from contextlib import redirect_stderr
import gzip
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import Documents, RecordStore


class LocalDocuments(unittest.TestCase):
    def setUp(self):
        import pandas as pd
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "calls.sqlite"
        self.calls = Documents("earnings call", db=self.path)
        self.data = pd.DataFrame([dict(company="Acme", cik=7, available="2025-03-31T21:01:00-04:00",
                                       text="Orders up €5.\r\n", publisher="Archive", url="https://example.org/call")])
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("model")))

    def test_evidence_cutoff_type_and_idempotence(self):
        self.assertEqual(self.calls.add(self.data, author_id="me"), 1)
        self.assertEqual(self.calls.add(self.data), 0)
        Documents("note", self.path).add(self.data.assign(text="Orders from research."))
        self.assertTrue(self.calls.search("orders", as_of="2025-03-31").empty)
        hits = self.calls.search("orders", as_of="2025-04-01")
        self.assertEqual(hits.text.tolist(), ["Orders up €5.\r\n"])
        row = hits.iloc[0]
        self.assertEqual(row.available, "2025-04-01T01:01:00.000000Z")
        self.assertEqual(row.end_byte, len(row.text.encode()))
        with RecordStore(self.path, as_of="2025-04-01") as store:
            source = store.read(row.source_id)
            self.assertEqual(source.author_id, "me")
            self.assertFalse(source.attributes["redistributable"])
            self.assertEqual(source.attributes["publisher"], "Archive")
            self.assertEqual(row.url, "https://example.org/call")
            self.assertEqual(store._db.execute("SELECT count(*) FROM link_visibility WHERE visible_from <= ?",
                                               (store.as_of,)).fetchone()[0], 2)
        with RecordStore(self.path) as store:
            result = store.export_layer(self.folder / "export.sqlite", version="1")
            self.assertEqual(result.withheld, 2)

    def test_relative_files_csv_and_subject_without_cik(self):
        manifest = self.folder / "manifest.csv"
        manifest.write_text("subject,available,path\nrefinery,2025-02-01,a.txt\nrefinery,2025-03-02,b.md.gz\n")
        (self.folder / "a.txt").write_bytes(b"Demand rose.\r\n")
        (self.folder / "b.md.gz").write_bytes(gzip.compress(b"# Demand\nFlat."))
        self.assertEqual(self.calls.add(manifest), 2)
        self.assertEqual(self.calls.search("demand", as_of="2025-03-01").text.tolist(), ["Demand rose.\r\n"])
        self.assertEqual(len(self.calls.search("demand", as_of="2025-03-02")), 2)

    def test_bad_input_rolls_back_without_replacing_evidence(self):
        import pandas as pd
        for changes in [dict(available="2025-03-01T10:00"), dict(text=" "), dict(cik="invalid"),
                        dict(url="file:///bad"), dict(text="rewritten")]:
            with self.subTest(changes), self.assertRaisesRegex(ValueError, "row 2"):
                self.calls.add(pd.concat([self.data, self.data.assign(**changes)]))
            self.assertTrue(self.calls.search("orders", as_of="2025-04-01").empty)
        with self.assertRaisesRegex(ValueError, "text or path"):
            self.calls.add(self.data.assign(path="missing"))
        with patch.dict("os.environ", STATED_READ_ONLY="1"), self.assertRaisesRegex(ValueError, "read-only"):
            self.calls.add(self.data)

    def test_features_select_only_this_type_and_latest_time(self):
        import pandas as pd
        from stated import Feature

        self.calls.add(self.data)
        self.calls.add(self.data.assign(available="2025-04-01T00:30Z", text="Earlier."))
        Documents("news", self.path).add(self.data.assign(available="2025-04-04", text="Other type."))
        raised = Feature("raised", "Did orders rise?", bool, documents=self.calls)
        plan = dict(ciks=[7], start="2025-01-01", end="2025-09-30")
        self.assertEqual(raised.estimate(**plan)["estimated_readings"], 1)
        answer = '{"value":true, "text":"Higher orders.", "passages":[1]}'
        with patch("stated.harness.ClaudeCode.answer_filing", return_value=answer) as reader:
            draft = raised.preview(ciks=[7], as_of="2025-04-05")
            self.assertEqual(draft.evidence.iloc[0][0]["quote"], self.data.text[0])
            self.assertEqual(draft.evidence.iloc[0][0]["url"], self.data.url[0])
            result = raised.run(**plan, progress=False)
            self.assertTrue(pd.isna(result.raised.iloc[0]))
            self.assertEqual(result.raised.tolist()[1:], [True, True])
            self.assertEqual(result.raised_available.iloc[1], pd.Timestamp("2025-04-01T01:01Z"))
            self.assertEqual(raised.estimate(**plan)["pending"], 0)
            raised.run(**plan, progress=False)
            self.assertEqual(reader.call_count, 2)
        with self.assertRaisesRegex(ValueError, "defined differently"):
            Feature("raised", raised.question, bool, documents=Documents("news", self.path)).estimate(**plan)
        with self.assertRaisesRegex(ValueError, "forms"):
            Feature("raised", raised.question, bool, forms=["10-Q"], documents=self.calls)

    def test_estimate_extends_a_saved_run_without_charging_for_the_same_document(self):
        from stated import Feature

        self.calls.add(self.data.assign(available="2025-02-01"))
        raised = Feature("raised", "Did orders rise?", bool, documents=self.calls)
        answer = '{"value":true, "text":"Higher orders.", "passages":[1]}'
        with patch("stated.harness.ClaudeCode.answer_filing", return_value=answer) as reader:
            raised.run(ciks=[7], start="2025-01-01", end="2025-03-31", progress=False)
            june = dict(ciks=[7], start="2025-04-01", end="2025-06-30")
            estimate = raised.estimate(**june)
            self.assertEqual((estimate["pending"], estimate["estimated_readings"]), (1, 0))
            self.assertEqual(raised.run(**june, progress=False).attrs["usage"]["calls"], 0)
            reader.assert_called_once()

    def test_read_table_by_subject_and_local_long_document_search(self):
        from stated import TableFeature

        text = ("Management discussed orders last year. " * 1400 +
                "Adjusted EPS guidance range from $4 to $5 for fiscal 2025.")
        self.calls.add(self.data.drop(columns="cik").assign(subject="north", available="2025-04-01", text=text))
        guidance = TableFeature("guidance", "What adjusted EPS guidance range?", {"metric": str, "low": float},
                                key="metric", documents=self.calls)
        answer = '{"period":"FY2025","rows":[{"metric":["EPS",[1]],"low":[4,[1]]}]}'
        with patch("stated.harness.ClaudeCode.answer_filing", return_value=answer) as reader:
            result = guidance.preview(subjects=["north"], as_of="2025-06-30")
            self.assertEqual(result.subject.tolist(), ["north"])
            self.assertTrue(result.available.isna().all())
            self.assertEqual(result.low.tolist(), [4.0])
            self.assertIn("from $4 to $5", str(reader.call_args))
            self.assertLess(len(str(reader.call_args)), 18000)
            with self.assertRaisesRegex(ValueError, "subject"):
                guidance.preview(subjects=["wrong"], as_of="2025-06-30")
            self.assertEqual(reader.call_count, 1)

    def test_subject_dates_and_no_catalog_for_an_empty_collection(self):
        from stated import Feature

        orders = Feature("orders", "Growth in orders?", float, units="percent", documents=self.calls)
        with patch("stated.pull.start_from_catalog", side_effect=AssertionError("catalog")), self.assertRaises(ValueError):
            orders.preview(subjects=["north"])
        self.calls.add(self.data.drop(columns="cik").assign(subject="north", available="2025-02-01", text="Up 8%."))
        self.calls.add(self.data.drop(columns="cik").assign(subject="north", available="2025-04-30", text="Down 5%."))
        plan = dict(subjects=["north"], start="2025-01-01", end="2025-06-30")
        self.assertEqual(orders.estimate(**plan)["estimated_readings"], 2)
        replies = ['{"value":8,"text":"Growth","passages":[1]}', '{"value":-5,"text":"Decline","passages":[1]}']
        with patch("stated.harness.ClaudeCode.answer_filing", side_effect=replies), \
                redirect_stderr(StringIO()) as log:
            frame = orders.run(**plan)
            self.assertIn("orders  2 of 2 cutoffs pending, about 2 documents to read", log.getvalue())
            self.assertIn("orders  1/2  Acme  2025-03-31  about 1 min left", log.getvalue())
            self.assertIn("orders  2/2  Acme  2025-06-30\n", log.getvalue())
            self.assertEqual(frame.orders.tolist(), [8, -5])
            self.assertEqual(frame.subject.tolist(), ["north", "north"])
            self.assertTrue(frame.orders_available.isna().all())
