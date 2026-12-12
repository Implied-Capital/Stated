"""Fixed cases for the company explorer and the curated Skyworks release sample."""

from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.demo import define_disclosure, prepare
from stated.disclosures import record_disclosure
from stated.ui.map import browse


SKYWORKS = "0000004127"
APPLE = "0000320193"
QORVO = "0001604778"
CUTOFF = "2026-07-09"
SPANS = {
    "terms": ("0001104659-25-102806", 4004, 4871, "0a1585e803820df90caf89cd9e3dc113a399390e8ff84bbb8bc40d166c924a3b"),
    "announcement": ("0001104659-25-102806", 22144, 22264, "9e7d5c61a01bf5a908d558df8f20872c34367f5affe4f947206ba2622ca9c026"),
    "annual": ("0000004127-25-000085", 292930, 293280, "23b7a08c80f3292b2ff70f607cc89d0867418377a3649a9bc05f777681affe75"),
    "status": ("0001104659-26-073096", 6525, 6568, "eb2a20cd90ff8a261a29f10ea48ca91378dbc2b881b9fc1f909418f346b63524"),
}


class MapSampleTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))

    def test_three_curated_readings_match_counterparties_and_filing_spans(self):
        path = prepare(self.folder)
        before = path.read_bytes()
        with RecordStore(path, read_only=True, as_of=CUTOFF) as db:
            entities = db.list_records(kind="Entity").records
            self.assertCountEqual([item.attributes["cik"] for item in entities], [SKYWORKS, APPLE, QORVO])
            subject, = db.list_records(kind="Entity", where={"cik": SKYWORKS}).records
            self.assertEqual(len(db.relationships(subject.id)), 2)
            self.assertEqual(sum(len(db.feature_values(feature.key).values) for feature in db.list_features()), 3)
        cases = [
            ("2025-10-28", "acquisition_target", QORVO, ["terms", "announcement"]),
            ("2025-11-07", "customer", APPLE, ["annual"]),
            ("2026-06-12", "acquisition_target", QORVO, ["terms", "announcement", "status"]),
        ]
        for day, kind, expected, spans in cases:
            with self.subTest(day=day), RecordStore(path, read_only=True, as_of=day) as db:
                item, = db.relationships(subject.id, kind=kind)
                self.assertEqual((item.as_of, db.read(item.other_id).attributes["cik"]), (day, expected))
                self.assertEqual(db.relationships(item.other_id), (item,))
                actual = []
                for citation in item.citations:
                    source = db.read(citation["source_id"])
                    attrs = source.attributes
                    self.assertEqual(attrs["cik"], SKYWORKS)
                    self.assertLessEqual(attrs["published"][:10], day)
                    excerpt = db.read_source_text(source.id, start_byte=citation["start_byte"],
                                                  end_byte=citation["end_byte"])
                    self.assertEqual(excerpt, citation["quote"])
                    actual.append((attrs["accession"], attrs["original_start_byte"], attrs["original_end_byte"],
                                   sha256(excerpt.encode()).hexdigest()))
                self.assertCountEqual(actual, [SPANS[name] for name in spans])
        current = browse(path, CUTOFF, identity=subject.id)
        product, = current["excerpts"]
        self.assertEqual(sha256(product["quote"].encode()).hexdigest(),
                         "dc6c949f8dc24f9d517136b71eef830c7ef672751ed7855e90f7b20ebf4c54df")
        ages = {item["kind"]: (date.fromisoformat(CUTOFF) - date.fromisoformat(item["as_of"])).days
                for item in current["relationships"]}
        self.assertEqual(ages, {"customer": 244, "acquisition_target": 27})
        self.assertEqual(path.read_bytes(), before)

    def test_source_excerpts_are_local_short_and_visible_only_after_the_link(self):
        path = self.folder / "excerpts.sqlite"
        with RecordStore(path, as_of="2025-01-02") as db:
            subject = db.create("Entity", text="Company", author_id="test")
            for text, attrs in [("No label", {}), ("€" * 1400, {"excerpt_title": "Long"}),
                                ("A short note.", {"excerpt_title": "Note"})]:
                source = db.ingest_source(description="Excerpt", document_text=text, author_id="test",
                                          attributes={"published": "2025-01-02"} | attrs)
                with RecordStore(path, as_of="2025-01-04") as linked:
                    linked.create_link(source.id, subject.id, "about", author_id="test")
        self.assertEqual(browse(path, "2025-01-03", identity=subject.id)["excerpts"], [])
        excerpt, = browse(path, "2025-01-04", identity=subject.id)["excerpts"]
        self.assertEqual((excerpt["title"], excerpt["quote"]), ("Note", "A short note."))

    def test_names_tickers_and_private_or_unidentified_parties(self):
        path = self.folder / "sample.sqlite"
        with RecordStore(path, layer="map") as db:
            seller = db.create("Entity", text="Pulp Works", author_id="fixture").id
            first = db.create("Entity", text="Fir Paper", author_id="fixture",
                              attributes={"cik": "0000000011", "aliases": ["Fir Mills"]}).id
            second = db.create("Entity", text="Fir Papers", author_id="fixture",
                               attributes={"cik": "0000000022"}).id
            for company, day, symbol in [(first, "2024-01-02", "FRX"), (first, "2025-01-02", "PPR"),
                                         (second, "2025-01-03", "FRX")]:
                source = db.ingest_source(description="Listing", author_id="fixture",
                                          document_text=f"Listing on {day} under {symbol}.",
                                          attributes={"published": day, "tickers": [symbol]})
                with RecordStore(path, as_of=day) as dated:
                    dated.create_link(source.id, company, "about", author_id="fixture")
            define_disclosure(db, "customer_concentration", author_id="fixture", start="2024-01-02")
        for day, query, expected in [
            ("2024-12-31", "FRX", [first]), ("2025-01-02", "FRX", []), ("2025-01-03", "FRX", [second]),
            ("2025-01-03", "11", [first]), ("2025-01-03", "fir mills", [first]),
            ("2025-01-03", "Fir Paper", [first, second]),
        ]:
            with self.subTest(query=query, day=day):
                matches = browse(path, day, query=query)["matches"]
                self.assertCountEqual([item["id"] for item in matches], expected)
        with RecordStore(path, layer="map", as_of="2025-02-01") as db:
            phrases = ["Fir Mills accounted for 20%.", "Privately held Hazel Ltd accounted for 12%.",
                       "One anonymous customer accounted for 10%.", "Fir accounted for another 5%."]
            document = "Résumé. " + " ".join(phrases)
            report = db.ingest_source(description="2024 concentration", document_text=document,
                                      attributes={"published": db.as_of}, author_id="fixture")
            citations = [{"source_id": report.id, "quote": text} for text in phrases]
            private = db.create("Entity", text="Hazel Ltd", author_id="fixture", citations=[citations[1]]).id
            parties = [{"other_id": first}, {"other_id": private}, {"label": "2024 anonymous"}, {"label": "2024 Fir"}]
            changes = [party | {"text": citation["quote"], "citations": [citation],
                               "attributes": {"value": share, "period": "2024", "named": named}}
                       for party, citation, share, named in zip(parties, citations, [0.2, 0.12, 0.1, 0.05],
                                                               [True, True, False, True], strict=True)]
            record_disclosure(db, "customer_concentration", seller, author_id="fixture",
                              text="Four customers.", changes=changes)
        before = path.read_bytes()
        self.assertFalse(browse(path, "2025-01-31", query="Hazel")["matches"])
        with RecordStore(path, read_only=True, as_of=CUTOFF) as db:
            self.assertCountEqual([entity.id for entity in db.list_records(kind="Entity").records],
                                  [seller, first, second, private])
            self.assertEqual(db.relationships(second), ())
            rows = db.relationships(seller)
            self.assertEqual({row.value: row.other_id for row in rows}, {0.2: first, 0.12: private, 0.1: None, 0.05: None})
            self.assertEqual(len(rows), 4)
            for row in rows:
                passage, = row.citations
                start = document.encode().index(row.text.encode())
                self.assertEqual((passage["start_byte"], passage["end_byte"]), (start, start + len(row.text.encode())))
                if row.other_id:
                    self.assertEqual(db.relationships(row.other_id), (row,))
        self.assertEqual(path.read_bytes(), before)
