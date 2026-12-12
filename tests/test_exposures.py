from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.exposures import ExposureSpec, exposures
from stated.market import Decision


def decision(day, security="A", issuer="issuer"):
    return Decision(day, security, issuer, 2, "2025-01-01", day + "T20:00:00Z", 2, "2025-01-01", None)


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "graph.sqlite"
        self.db = self.enterContext(RecordStore(self.path))
        self.company = self.db.create("Entity", text="Company", attributes={"issuer_id": "issuer"}, author_id="test").id
        self.dates = [decision(f"2026-10-{day}") for day in (21, 22, 23, 26, 27)]

    def series(self, kind, data, **options):
        definition = self.db.define_feature(key="reading", author_id="test", type=kind,
                                            instructions="Record the value.", **options)
        rows = "".join(f"issuer,{n},{value},{stamp}\n" for n, (stamp, value) in enumerate(data))
        source = self.db.ingest_table(description="Series", table_text="issuer,period,value,available\n" + rows,
                                      author_id="test", attributes={"published": "2025-01-01T00:00:00Z"})
        self.db.import_feature(definition.id, source.id, author_id="test", identity={"issuer_id": "issuer"},
                               period="period", published="available", value="value", nulls="unknown")
        return ExposureSpec(definition.id, identity="issuer_id")

    def test_preclose_versions_unknowns_shared_listings_and_missing_mapping(self):
        spec = self.series("number", [("2026-10-21T14:00:00Z", "0.03"), ("2026-10-22T20:10:33Z", "0.04"),
                                      ("2026-10-26T16:00:00-04:00", "0"), ("2026-10-27T10:00:00Z", "")])
        before = self.path.read_bytes()
        rows = exposures(self.db, replace(spec, scale=100), self.dates)
        self.assertEqual([r.value for r in rows], [3, 3, 4, 4, None])
        self.assertEqual(rows[-1].reason, "unknown_value")
        self.assertEqual(rows[0].reading_id, rows[1].reading_id)
        self.assertEqual(rows[2].available, "2026-10-22T20:10:33Z")
        self.assertEqual(self.db.read(rows[2].reading_id).attributes["value"], 0.04)
        with RecordStore(self.path, read_only=True, as_of="2026-10-22") as earlier:
            self.assertEqual(exposures(earlier, replace(spec, scale=100), self.dates[:2]), rows[:2])
            with self.assertRaisesRegex(ValueError, "cutoff"):
                exposures(earlier, spec, self.dates)
        self.assertEqual(self.path.read_bytes(), before)
        second = decision("2026-10-22", security="B")
        unknown = decision("2026-10-22", issuer="missing")
        a, b, missing, excluded = exposures(self.db, spec, [self.dates[1], second, unknown,
                                                            replace(second, excluded="not_tradable")])
        self.assertEqual((a.value, a.reading_id), (b.value, b.reading_id))
        self.assertEqual((missing.reason, excluded.reason), ("unmatched_identity", "not_tradable"))
        self.db.create("Entity", text="Duplicate", attributes={"issuer_id": "issuer"}, author_id="test")
        self.assertEqual(exposures(self.db, spec, [second])[0].reason, "ambiguous_identity")

    def test_boolean_zero_and_date_only_evidence(self):
        spec = self.series("boolean", [("2026-10-22T17:00:00Z", "false"), ("2026-10-23T10:00:00Z", "true"),
                                        ("2026-10-26", "false")])
        rows = exposures(self.db, spec, self.dates)
        self.assertEqual([r.value for r in rows], [None, 0, 1, None, None])
        self.assertEqual((rows[0].reason, rows[-1].reason), ("no_eligible_reading", "unknown_availability"))
        for options in ({"identity": "ticker"}, {"member": "A"}, {"scale": True}, {"scale": float("inf")}):
            with self.assertRaises(ValueError):
                exposures(self.db, replace(spec, **options), self.dates)

    def test_categorical_contrast_excludes_unrelated_classes(self):
        spec = self.series("category", [("2026-10-21T14:00:00Z", "B"), ("2026-10-22T14:00:00Z", "A"),
                                         ("2026-10-23T14:00:00Z", "C")], categories=["A", "B", "C"])
        with self.assertRaisesRegex(ValueError, "reference"):
            exposures(self.db, spec, self.dates)
        rows = exposures(self.db, replace(spec, category="A", reference="B"), self.dates)
        self.assertEqual([r.value for r in rows[:3]], [0, 1, None])
        self.assertEqual(rows[2].reason, "outside_contrast")

    def test_business_mix_uses_the_set_at_the_eligible_head(self):
        key = "business_mix"
        definition = self.db.define_feature(key=key, type="number", categories=["power", "other"],
                                            instructions="Revenue shares.", author_id="test")
        prior = {}
        for day, share, time in (("2026-10-21", 0.8, "10:00:00"), ("2026-10-22", 1, "20:10:33")):
            with RecordStore(self.path, as_of=day) as dated:
                text = f"Power represents {share} of sales."
                source = dated.ingest_source(description="Report", document_text=text, author_id="test",
                                             attributes={"published": day + "T" + time + "Z"})
                records, links = [], []
                for ref, attrs in (("line", {"set": definition.id, "member": "power", "key": key + ":power", "kind": key}),
                                   ("head", {"feature": definition.id, "key": key})):
                    records.append({"ref": ref, "kind": "Variable", "text": text, "attributes": attrs | {"value": share},
                                    "citations": [{"source_id": source.id, "quote": text}]})
                    links.append({"from_id": ref, "to_id": self.company, "relation": "about"})
                    if prior:
                        links.append({"from_id": ref, "to_id": prior[ref].id, "relation": "updates"})
                prior = dated.contribute(records=records, links=links, author_id="test").records
        spec = ExposureSpec(key, identity="issuer_id", member="power")
        rows = exposures(self.db, spec, self.dates[:3])
        self.assertEqual([r.value for r in rows], [0.8, 0.8, 1])
        self.assertEqual(rows[2].member_id, prior["line"].id)
        other = exposures(self.db, replace(spec, member="other"), self.dates[:3])
        self.assertEqual([r.value for r in other], [None, None, 0])
        self.assertEqual(other[0].reason, "missing_member")
