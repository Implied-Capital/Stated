import contextlib
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.cli import main
from stated.features import derive


class FeatureTableTests(unittest.TestCase):
    """The daily feature table and the change-point export read values by definition, forward-filled, with
    the date each value is dated and the latest date it was read."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.bank = db.create("Entity", text="Bank", author_id="setup").id
            self.share = db.define_feature(author_id="r", key="share", type="number", instructions="The share.")
            self.cut = db.define_feature(author_id="r", key="cut", type="boolean", instructions="Dividend cut.")
        with RecordStore(self.path, as_of="2023-01-02") as db:  # A Variable is written only at a cutoff.
            # A driver model's Variable sharing the key is not a value of the feature.
            model = db.create("Variable", text="share", author_id="model", attributes={"key": "share", "value": 99})
            db.create_link(model.id, self.bank, "about", author_id="model")

    def value(self, day, definition, value):
        with RecordStore(self.path, as_of=day) as db:
            return db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "v",
                "attributes": {"key": definition.key, "feature": definition.id, "value": value}}],
                links=[{"from_id": "v", "to_id": self.bank, "relation": "about"}]).records["v"]

    def test_a_dynamic_models_output_is_its_features_value(self):
        with RecordStore(self.path) as db:
            run_rate = db.define_feature(author_id="r", key="revenue_run_rate", type="number", units="USD millions",
                                         instructions="Maintain the bank's driver model; the value is its output.")
        with RecordStore(self.path, as_of="2023-02-15") as db:  # The first session builds the model.
            built = db.contribute(author_id="agent", records=[
                {"ref": "m", "kind": "Model", "text": "Bank revenue: earning assets times margin."},
                {"ref": "assets", "kind": "Variable", "text": "Earning assets", "attributes": {"key": "assets", "role": "input", "value": 1000}},
                {"ref": "nim", "kind": "Variable", "text": "Net interest margin", "attributes": {"key": "nim", "role": "input", "value": 0.03}},
                {"ref": "out", "kind": "Variable", "text": "Revenue run-rate", "attributes": {
                    "key": "revenue_run_rate", "role": "output", "feature": run_rate.id, "formula": "assets * nim"}}],
                links=[{"from_id": r, "to_id": "m", "relation": "in_model"} for r in ("assets", "nim", "out")]
                      + [{"from_id": "out", "to_id": r, "relation": "depends_on"} for r in ("assets", "nim")]
                      + [{"from_id": r, "to_id": self.bank, "relation": "about"} for r in ("m", "out")]).records
            db.fill_model(built["m"].id, author_id="agent")
        with RecordStore(self.path, as_of="2023-05-15") as db:  # A later session moves an input and refills.
            db.patch(built["nim"].id, author_id="agent", attributes={"value": 0.025})
            filled = db.fill_model(built["m"].id, author_id="agent")
            self.assertEqual([(f.key, f.value) for f in filled.written], [("revenue_run_rate", 25.0)])
            # About the Entity the output is a given value: its formula belongs to the model.
            self.assertEqual(db.check_model(self.bank).checked, ())
            self.assertEqual(db.fill_model(self.bank, author_id="agent").written, ())
        with RecordStore(self.path) as db:
            rows = db.state_rows(entity_id=self.bank, features=["revenue_run_rate"], start="2023-01-01", end="2023-06-30")
            self.assertEqual([(r.date, r.values["revenue_run_rate"]) for r in rows],
                             [("2023-02-15", 30.0), ("2023-05-15", 25.0)])

    def test_the_table_forward_fills_values_with_when_they_were_dated_and_read(self):
        first = self.value("2023-01-03", self.share, 0.4)
        with RecordStore(self.path, as_of="2023-01-05") as db:
            db.confirm_value(first.id, author_id="agent")
        self.value("2023-01-05", self.cut, True)
        self.value("2023-01-06", self.share, 0.6)
        with RecordStore(self.path) as db:
            table = db.feature_table(start="2023-01-02", end="2023-01-09", every="weekday")
            self.assertEqual(table.columns, ("subject_id", "subject", "date", "cut", "cut_as_of", "cut_checked", "cut_available",
                                             "share", "share_as_of", "share_checked", "share_available"))
            self.assertEqual([row[2:] for row in table.rows], [
                ("2023-01-02", None, None, None, None, None, None, None, None),
                ("2023-01-03", None, None, None, None, 0.4, "2023-01-03", "2023-01-03", None),
                ("2023-01-04", None, None, None, None, 0.4, "2023-01-03", "2023-01-03", None),
                ("2023-01-05", True, "2023-01-05", "2023-01-05", None, 0.4, "2023-01-03", "2023-01-05", None),
                ("2023-01-06", True, "2023-01-05", "2023-01-05", None, 0.6, "2023-01-06", "2023-01-06", None),
                ("2023-01-09", True, "2023-01-05", "2023-01-05", None, 0.6, "2023-01-06", "2023-01-06", None)])
            self.assertEqual(len(db.feature_table(["share"], [self.bank], start="2023-01-01", end="2023-01-09").rows), 9)
            self.assertEqual([(r.date, r.values) for r in db.state_rows(start="2023-01-01", end="2023-01-09")],
                             [("2023-01-03", {"share": 0.4}), ("2023-01-05", {"share": 0.4, "cut": True}),
                              ("2023-01-06", {"share": 0.6, "cut": True})])
            for options, message in (({"every": "hour"}, "day or weekday"), ({"end": "2022-12-31"}, "not be after"),
                                     ({"features": [self.share.id, "share"]}, "one definition per key")):
                with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                    db.feature_table(**{"start": "2023-01-02", **options})
        with RecordStore(self.path, as_of="2023-01-05") as then:
            self.assertEqual(then.feature_table(["share"], start="2023-01-05").rows[0][3:],
                             (0.4, "2023-01-03", "2023-01-05", None))
            with self.assertRaisesRegex(ValueError, "after the cutoff"):
                then.feature_table(start="2023-01-05", end="2023-01-06")

    def test_availability_follows_evidence_and_survives_a_confirmation(self):
        with RecordStore(self.path) as db:
            release, filing = [db.ingest_source(description="Results", document_text=f"{stamp} Four percent.", author_id="setup",
                                                attributes={"published": stamp}).id for stamp in
                               ("2026-10-22T11:02:49Z", "2026-10-22T16:10:33-04:00")]
            db.define_feature(author_id="r", key="percent", type="number", instructions="Share in percent.",
                              formula="share * 100")
        with RecordStore(self.path, as_of="2026-10-22") as db:
            records = db.contribute(author_id="agent", records=[
                {"ref": "fact", "kind": "Finding", "text": "Four percent.",
                 "citations": [{"source_id": filing, "quote": "Four percent."}]},
                {"ref": "v", "kind": "Variable", "text": "Share", "attributes": {
                    "key": "share", "feature": self.share.id, "value": 0.04},
                 "citations": [{"source_id": release, "quote": "Four percent."}]}],
                links=[{"from_id": "v", "to_id": self.bank, "relation": "about"},
                       {"from_id": "v", "to_id": "fact", "relation": "depends_on"}]).records
            derive(db, self.bank, author_id="formula")
        with RecordStore(self.path, as_of="2026-10-23") as db:
            db.confirm_value(records["v"].id, author_id="agent")
        self.value("2026-10-24", self.share, 0.03)
        with RecordStore(self.path, as_of="2026-10-23", read_only=True) as db:
            table = db.feature_table(["share", "percent"], start="2026-10-21")
            rows = [dict(zip(table.columns, row)) for row in table.rows]
            for row in rows[1:]:
                self.assertEqual(row["share_available"], "2026-10-22T20:10:33Z")
                self.assertEqual(row["percent_available"], row["share_available"])
            self.assertEqual(rows[-1]["share_as_of"], "2026-10-22")
            self.assertEqual(rows[-1]["share_checked"], "2026-10-23")
        with RecordStore(self.path) as db:
            self.assertIsNone(db.feature_table(["share"], start="2026-10-24", end="2026-10-24").rows[0][-1])

    def test_a_release_without_a_precise_time_leaves_availability_unknown(self):
        for stamp in ("2023-01-02", "2023-01-02T10:00:00", "2023-01-02Tbad"):
            with self.subTest(stamp=stamp), RecordStore(self.path, as_of="2023-01-03") as db:
                subject = db.create("Entity", text="Company", author_id="setup")
                releases = [db.ingest_source(description="Filing", document_text="Sales", allow_duplicate=True, author_id="setup",
                                             attributes={"published": time}).id
                            for time in ("2023-01-02T09:00:00Z", stamp)]
                db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "Share",
                    "attributes": {"key": "share", "feature": self.share.id, "value": 0.4},
                    "citations": [{"source_id": s, "quote": "Sales"} for s in releases]}],
                    links=[{"from_id": "v", "to_id": subject.id, "relation": "about"}])
                self.assertIsNone(db.feature_table(["share"], [subject.id], start="2023-01-03").rows[0][-1])

    def test_coverage_subjects_and_series_read_each_value_with_when_it_was_dated_and_read(self):
        with RecordStore(self.path) as db:
            other = db.create("Entity", text="Another bank", author_id="setup").id
            db.schedule_feature("share", every="weekday", start="2023-01-02")
            # Instructions written on 2023-01-04: values dated by then may carry hindsight.
            db._db.execute("UPDATE features SET written_at = '2023-01-04T12:00:00+00:00' WHERE id = ?", (self.share.id,))
        first = self.value("2023-01-03", self.share, 0.4)
        with RecordStore(self.path, as_of="2023-01-05") as db:
            db.confirm_value(first.id, author_id="agent")
        self.value("2023-01-05", self.cut, True)
        second = self.value("2023-01-06", self.share, 0.6)
        with RecordStore(self.path, as_of="2023-01-04") as db:
            db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "v",
                "attributes": {"key": "share", "feature": self.share.id, "value": None}}],
                links=[{"from_id": "v", "to_id": other, "relation": "about"}])
        with RecordStore(self.path, as_of="2023-01-09") as db:
            self.assertEqual([(c.definition.key, c.subjects, c.latest) for c in db.feature_coverage()],
                             [("cut", 1, "2023-01-05"), ("share", 2, "2023-01-06")])
            found = db.feature_subjects("share")
            self.assertEqual([(s.subject, s.value_id, s.value, s.as_of, s.checked, s.values) for s in found.subjects],
                             [("Another bank", found.subjects[0].value_id, None, "2023-01-04", "2023-01-04", 1),
                              ("Bank", second.id, 0.6, "2023-01-06", "2023-01-06", 2)])
            # Due: the bank's 2, 4 and 9 January and the other bank's weekdays but the 4th.
            self.assertEqual((found.earlier, found.in_sample, found.due), ((), 2, 8))
            series = db.feature_series("share", self.bank[:8])
            self.assertEqual([(p.id, p.as_of, p.value, p.author_id, p.in_sample) for p in series.points],
                             [(first.id, "2023-01-03", 0.4, "agent", True), (second.id, "2023-01-06", 0.6, "agent", False)])
            self.assertEqual((series.subject, series.checks), ("Bank", ("2023-01-05",)))
            with self.assertRaisesRegex(ValueError, "not an Entity"):
                db.feature_series("share", first.id)
            with self.assertRaises(KeyError):
                db.feature_series("missing", self.bank)
        with RecordStore(self.path, as_of="2023-01-04") as then:
            series = then.feature_series("share", self.bank)
            self.assertEqual(([p.as_of for p in series.points], series.checks), (["2023-01-03"], ()))
            self.assertEqual([s.checked for s in then.feature_subjects("share").subjects], ["2023-01-04", "2023-01-03"])
        with RecordStore(self.path) as db:
            replacement = db.define_feature(author_id="r", key="share", type="number", instructions="The new share.",
                                            replaces=self.share.id)
            found = db.feature_subjects("share")
            self.assertEqual((found.definition.id, [d.id for d in found.earlier], found.subjects, found.due),
                             (replacement.id, [self.share.id], (), None))
            self.assertEqual(len(db.feature_subjects(self.share.id).subjects), 2)

    def test_cli_writes_the_table_as_csv(self):
        with RecordStore(self.path, as_of="2023-01-03") as db:
            source = db.ingest_source(description="Page", document_text="No cut.", author_id="setup",
                attributes={"published": "2023-01-02T09:00:00Z", "retrieved_at": "2023-01-03T10:30:00Z"})
            db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "No cut.",
                "attributes": {"key": "cut", "feature": self.cut.id, "value": False},
                "citations": [{"source_id": source.id, "quote": "No cut."}]}],
                links=[{"from_id": "v", "to_id": self.bank, "relation": "about"}])
        out = self.path.with_name("table.csv")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(main(["--db", str(self.path), "feature-table", "--feature", "cut", "--subject",
                                   self.bank[:8], "--from", "2023-01-02", "--to", "2023-01-03", "--out", str(out)]), 0)
        self.assertEqual(json.loads(printed.getvalue())["rows"], 2)
        with open(out, newline="", encoding="utf-8") as file:
            rows = list(csv.reader(file))
        self.assertEqual(rows, [["subject_id", "subject", "date", "cut", "cut_as_of", "cut_checked", "cut_available"],
                                [self.bank, "Bank", "2023-01-02", "", "", "", ""],
                                [self.bank, "Bank", "2023-01-03", "false", "2023-01-03", "2023-01-03", "2023-01-03T10:30:00Z"]])


if __name__ == "__main__":
    unittest.main()
