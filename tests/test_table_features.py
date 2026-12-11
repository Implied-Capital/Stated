from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.cli import main
from stated.features import derive


class TableFeatureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "research.sqlite"
        self.store = self.enterContext(RecordStore(self.path))
        self.subject = self.entity()
        self.definition = self.store.define_feature(key="sales", type="number", min=0, units="USD",
                                                    author_id="test", instructions="Reported sales.")
        self.mapping = dict(author_id="loader", identity={"cik": "issuer"}, value="amount", units="USD",
                            period="month", published="released", revision="edition")

    def entity(self):
        return self.store.create("Entity", text="Café", author_id="test", attributes={"cik": "0000000001"}).id

    def source(self, rows, published="2026-02-02T10:00:00Z"):
        return self.store.ingest_table(description="Monthly sales", author_id="test",
            table_text="\ufeffissuer,month,amount,released,edition,note\r\n" + rows,
            attributes={"published": published}).id

    def test_release_restated_later_replay_and_dry_run(self):
        first = self.source('0000000001,2026-01,15,2026-02-01T10:00:00Z,1,"Café\r\nSales"\r\n')
        mapping = self.folder / "mapping.json"
        mapping.write_text(json.dumps(self.mapping))
        command = ["--db", str(self.path), "import-feature", "sales", first, "--input", str(mapping)]
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(command + ["--dry-run"]), 0)
        self.assertEqual(json.loads(out.getvalue())["would_add"], 1)
        self.assertEqual(self.store.feature_values("sales").values, ())
        with redirect_stdout(StringIO()):
            self.assertEqual(main(command), 0)
        second = self.source("0000000001,2026-01,18,2026-03-04T10:00:00-05:00,2,revised", "2026-03-02T00:00:00Z")
        self.assertEqual(self.store.import_feature("sales", second, **self.mapping)["added"], 1)
        for source in (first, second):
            self.assertEqual(self.store.import_feature("sales", source, **self.mapping)["unchanged"], 1)
        for day, expected in (("2026-01-31", []), ("2026-02-02", [15]), ("2026-03-03", [15]), ("2026-03-04", [15, 18])):
            with RecordStore(self.path, read_only=True, as_of=day) as dated:
                self.assertEqual([row["value"] for row in dated.feature_values("sales").values], expected)
        original, corrected = self.store.feature_values("sales").values
        self.assertEqual(corrected["updates"], original["id"])
        self.assertEqual(corrected["period"], "2026-01")
        self.assertEqual(self.store.read(corrected["id"]).attributes["imported"]["revision"], "2")
        self.assertTrue(original["evidence"][0]["quote"].endswith('"Café\r\nSales"'))
        for day, stamp in (("2026-02-02", "2026-02-02T10:00:00Z"), ("2026-03-04", "2026-03-04T15:00:00Z")):
            table = self.store.feature_table(["sales"], start=day, end=day)
            self.assertEqual(table.rows[0][-1], stamp)

    def test_bad_row_rejects_everything(self):
        first = "0000000001,2026-01,15,2026-02-01T00:00:00Z,1,ok\n"
        for row, error in (("0000000001,2026-01,16,2026-02-01T00:00:00Z,2,conflict", "duplicate"),
                           ("0000000001,2026-02,-1,2026-03-01,2,negative", "not a value"),
                           ("0000000001,2026-02,10,2026-03-01T09:00:00,2,zone", "time zone"),
                           ("0000000001,2026-02,NaN,2026-03-01,2,type", "invalid number"),
                           ("0000000001,2026-02,,2026-03-01,2,null", "empty value"),
                           ("0000000002,2026-02,10,2026-03-01,2,unmatched", "found 0")):
            with self.subTest(error), self.assertRaisesRegex(ValueError, "row 3: .*" + error):
                self.store.import_feature("sales", self.source(first + row), **self.mapping)
            self.assertEqual(self.store.feature_values("sales").values, ())
        self.entity()
        with self.assertRaisesRegex(ValueError, "found 2"):
            self.store.import_feature("sales", self.source(first), **self.mapping)

    def test_unknown_and_zero_are_distinct_with_multibyte_and_multiline_rows(self):
        source = self.source('0000000001,2026-01,,2026-02-01,1,"café\nnotes"\n0000000001,2026-02,0,2026-03-01,1,zero')
        self.store.import_feature("sales", source, **self.mapping, nulls="unknown")
        first, second = self.store.feature_values("sales").values
        self.assertIsNone(first["value"])
        self.assertEqual(second["value"], 0)
        self.assertIsNone(second["updates"])
        self.assertEqual(second["evidence"][0]["quote"], "0000000001,2026-02,0,2026-03-01,1,zero")

    def test_correction_keeps_its_period_after_a_newer_observation(self):
        source = self.source("0000000001,2026-01,10,2026-02-03,1,first\n"
                             "0000000001,2026-02,20,2026-03-03,1,next\n"
                             "0000000001,2026-01,12,2026-03-06,2,corrected")
        self.store.import_feature(self.definition.id, source, **self.mapping)
        first, second, correction = self.store.feature_values("sales").values
        self.assertIsNone(second["updates"])
        self.assertEqual(correction["updates"], first["id"])
        self.assertIsNone(self.store.feature_table(["sales"], start="2026-03-06", end="2026-03-06").rows[0][-1])

    def test_mapping_requires_matching_units_and_stable_identifiers(self):
        source = self.source("0000000001,2026-01,15,2026-02-01,1,ok")
        for change, error in (({"units": "EUR"}, "units must match"), ({"identity": {"ticker": "issuer"}}, "stable"),
                              ({"value": "price"}, "unknown table column")):
            with self.assertRaisesRegex(ValueError, error):
                self.store.import_feature("sales", source, **(self.mapping | change))

    def test_derived_feature_rests_on_the_table_and_an_agent_reading(self):
        source = self.source("0000000001,2026-01,15,2026-02-03T16:00:00Z,1,ok")
        self.store.import_feature("sales", source, **self.mapping)
        share = self.store.define_feature(key="share", type="number", instructions="Share.", author_id="test")
        self.store.define_feature(key="amount", type="number", instructions="Portion.", author_id="test", formula="sales * share")
        with RecordStore(self.path, as_of="2026-02-03") as dated:
            report = dated.ingest_source(description="Customer", document_text="Share 40%", author_id="test",
                                         attributes={"published": "2026-02-03T11:00:00Z"})
            dated.contribute(author_id="agent", records=[{"ref": "line", "kind": "Variable", "text": "40%",
                "attributes": {"key": "share", "feature": share.id, "value": 0.4},
                "citations": [{"source_id": report.id, "quote": "Share 40%"}]}],
                links=[{"from_id": "line", "to_id": self.subject, "relation": "about"}])
            derive(dated, self.subject, author_id="test")
            result, = dated.feature_values("amount").values
            self.assertEqual(result["value"], 6)
            self.assertEqual({entry["source_id"] for entry in result["evidence"]}, {source, report.id})
            locator, = [entry["imported"] for entry in result["evidence"] if entry["source_id"] == source]
            self.assertEqual((locator["column"], locator["row"]), ("amount", 2))
            daily = dated.feature_table(["amount"], start="2026-02-03", end="2026-02-03")
            self.assertEqual(daily.rows[0][-1], "2026-02-03T16:00:00Z")
            links = dated.connections(result["id"], relation="depends_on")
            self.assertEqual({item.attributes["citations"][0]["source_id"] for item in links.records.values()},
                             {source, report.id})
