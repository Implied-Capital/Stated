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

    def test_map_exposes_only_events_available_by_the_cutoff(self):
        from stated.ui.map import browse

        self.publish(self.row)
        self.assertEqual(browse(self.path, "2026-01-01", identity=self.company)["acquisitions"], [])
        result = browse(self.path, "2026-01-02", identity=self.company)
        event, = result["acquisitions"]
        self.assertEqual((event["role"], event["cash_per_share"]), ("target", 52))
        self.assertIn("$52.00", event["citations"][0]["quote"])
        self.assertFalse(result["relationships"])

    def test_same_passage_reported_twice_appears_once_but_a_new_term_is_distinct(self):
        from stated.ui.map import browse

        repeated = self.row | dict(key="0000000001_20260102f")
        revised = self.row | dict(key="0000000001_20260102", event="change", choice=True)
        self.publish(self.row, repeated, revised)
        events = browse(self.path, "2026-01-02", identity=self.company)["acquisitions"]
        self.assertCountEqual([e["event"] for e in events], ["agreement", "change"])
        with RecordStore(self.path, read_only=True) as db:
            value, = db.feature_values(KEY).values
            self.assertEqual(len(db.read(value["id"]).attributes["events"]), 3)

    def test_risk_reads_target_events_from_their_latest_input(self):
        try:
            from stated.risk.acquisitions import readings
        except ModuleNotFoundError as error:
            if error.name in ("pandas", "numpy", "scipy"):
                self.skipTest("requires the risk extra")
            raise

        self.publish(self.row)
        with RecordStore(self.path, read_only=True, as_of="2026-01-01") as db:
            self.assertTrue(readings(db).empty)
        with RecordStore(self.path, read_only=True, as_of="2026-01-02") as db:
            event, = readings(db).itertuples()
            self.assertEqual(event.accepted.isoformat(), "2026-01-02T16:00:00-05:00")
            self.assertEqual(event.cash_per_share, 52)
            self.assertEqual(db.read(event.record_id).attributes["value"], "agreement")

    def test_later_form_controls_visibility_and_intraday_availability(self):
        trigger = dict(form="425", accession="0000000001-26-000001", published="2026-01-03T01:00:00Z")
        with self.assertRaisesRegex(ValueError, "announcement day"):
            self.publish(self.row | dict(trigger=trigger))
        self.publish(self.row | dict(trigger=trigger, key="0000000001_20260102"))
        with RecordStore(self.path, read_only=True, as_of="2026-01-02") as db:
            self.assertFalse(db.feature_values(KEY).values)
        with RecordStore(self.path, read_only=True) as db:
            value, = db.feature_values(KEY).values
            event, = db.read(value["id"]).attributes["events"]
            self.assertEqual(event["trigger"], trigger)
            self.assertEqual(event["accepted"], trigger["published"])
            row, = db.feature_table([KEY], start="2026-01-03", end="2026-01-03").rows
            self.assertEqual(row[-1], trigger["published"])
            try:
                from stated.risk.acquisitions import readings
            except ModuleNotFoundError as error:
                if error.name not in ("pandas", "numpy", "scipy"):
                    raise
            else:
                self.assertEqual(readings(db).accepted.iloc[0].isoformat(), "2026-01-02T20:00:00-05:00")

    def test_invalid_input_never_reaches_base(self):
        for change in [dict(quote_terms="The buyer offered $52.00."), dict(cash_per_share=45),
                       dict(first_published="2025-12-01T00:00:00Z"), dict(event="rumor"),
                       dict(key="0000000022_20260101", cik="0000000022")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.publish(self.row | change)
        with RecordStore(self.path, read_only=True) as db:
            self.assertEqual(list(db.list_features()), [])
