from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from stated import LayerWriter, RecordStore
from stated.acquisition_filings import KEY, build


class FilingTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.work / "catalog.sqlite"
        writer = LayerWriter(self.path, name="base", version="2026.01.10", author_id="test")
        self.company = str(uuid4())
        writer.entity(self.company, "Example", {"cik": "0000000001"})
        self.documents = [str(uuid4()) for _ in range(3)]
        for i, text in enumerate(("Résumé · Buyer agreed to pay **$52.00** per share.", "Further details.",
                                  "The parties terminated the agreement.")):
            writer.source(self.documents[i], "Report", text, about=[self.company], attributes={
                "cik": "0000000002" if i == 1 else "0000000001", "other_ciks": ["0000000001"],
                "form": "8-K", "document": "8-K", "published": f"2026-01-0{i+1}T21:00:00Z"})
        writer.seal()
        with RecordStore(self.path) as db:
            db.start_own_layer()
        self.row = dict(key="0000000001_20260101", cik="0000000001", documents=self.documents[:2],
                        first_published="2026-01-01T21:00:00Z", reader="test", role="target", event="agreement",
                        acquirer="Buyer", target="Example", choice=False, cash_per_share=52,
                        quote_terms="Buyer agreed to pay $52.00 per share.")

    def publish(self, *rows):
        return build(self.path, rows, self.work / "out", version="2026.01.10")

    def test_multiple_reports_and_later_resolution(self):
        entry = self.publish(self.row)
        self.assertEqual(entry["through"], "2026-01-02")
        with RecordStore(self.path, read_only=True, as_of="2026-01-01") as db:
            self.assertEqual(db.feature_values(KEY).values, ())
        with RecordStore(self.path, read_only=True) as db:
            first, = db.feature_values(KEY).values
            self.assertIn("**$52.00**", first["evidence"][0]["quote"])
            self.assertEqual(first["evidence"][1]["quote"], "Further details.")
            reading, = db.read(first["id"]).attributes["events"]
            self.assertEqual(reading["accepted"], "2026-01-02T21:00:00Z")
        end = self.row | dict(key="0000000001_20260103f", documents=self.documents[2:], event="ended",
                              first_published="2026-01-03T21:00:00Z", cash_per_share=None, quote_terms=None)
        self.assertEqual(self.publish(end)["records_added"], 1)
        with RecordStore(self.path, read_only=True) as db:
            original, resolution = db.feature_values(KEY).values
            self.assertEqual(first, original)
            self.assertEqual(resolution["updates"], first["id"])
            self.assertEqual(resolution["value"], "ended")
            self.assertIn("terminated", resolution["evidence"][0]["quote"])
        with self.assertRaisesRegex(ValueError, "backfill"):
            self.publish(end)

    def test_multiple_readings_on_one_day(self):
        self.publish(self.row, self.row | dict(key="0000000001_20260102f", event="change"))
        with RecordStore(self.path, read_only=True) as db:
            value, = db.feature_values(KEY).values
            self.assertEqual(value["value"], "multiple")
            self.assertEqual(len(db.read(value["id"]).attributes["events"]), 2)

    def test_invalid_input_never_reaches_base(self):
        for change in [dict(quote_terms="The buyer offered $52.00."), dict(cash_per_share=45),
                       dict(first_published="2025-12-01T00:00:00Z"), dict(event="rumor"),
                       dict(key="0000000022_20260101", cik="0000000022")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.publish(self.row | change)
        with RecordStore(self.path, read_only=True) as db:
            self.assertEqual(list(db.list_features()), [])
