from datetime import date
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore, TableFeature


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class TableTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "research.sqlite"
        with RecordStore(self.path) as store:
            self.entity = store.create("Entity", text="Example", attributes={"cik": "123"}, author_id="test").id
            for year, value in [(2023, 80), (2024, 70)]:
                doc = store.ingest_source(description=f"10-K FY{year}", author_id="test",
                                          attributes=dict(form="10-K", published=f"{year+1}-02-01T21:00:00Z",
                                                          fiscal_year=year, url=f"filing/{year}"),
                                          document_text=f"Sales in € millions.\nEast {value}, West {100-value}.")
                store.create_link(doc.id, self.entity, "about", author_id="test")
        self.plan = dict(ciks=[123], start="2024-01-01", end="2025-03-31", progress=False)
        self.feature = TableFeature("regions", "Sales by region", dict(region=str, sales=float),
                                    key="region", db=self.path)
        self.reader = self.enterContext(patch("stated.harness.ClaudeCode.answer_filing"))
        self.reader.return_value = self.reply()

    @staticmethod
    def reply(year=2023, east=80, refs=(1,)):
        return json.dumps(dict(period=f"FY{year}", rows=[
            dict(region=["East", [1]], sales=[east, list(refs)]),
            dict(region=["West", [1]], sales=[100-east, [1]])]))

    def test_preview_resume_and_same_row_count_on_new_filing(self):
        sample = self.feature.preview(ciks=[123], as_of="2024-03-31")
        self.assertEqual(sample.sales.tolist(), [80, 20])
        self.assertTrue(sample.reading.isna().all())
        self.assertEqual(sample.url.tolist(), ["filing/2023"] * 2)
        with RecordStore(self.path, read_only=True) as store:
            self.assertFalse(store.list_features())
        estimate = self.feature.estimate(ciks=[123], start="2024-01-01", end="2025-03-31", sample=sample)
        self.assertEqual(estimate["estimated_readings"], 2)
        self.reader.side_effect = [self.reply(), self.reply(2024, 70)]
        df = self.feature.run(**self.plan)
        self.assertEqual(df.sales.tolist(), [80, 20] * 4 + [70, 30])
        self.assertEqual(df.reading.nunique(), 2)
        self.assertEqual(df.iloc[-1].period, "FY2024")
        self.assertEqual(df.available.iloc[0].isoformat(), "2024-02-01T21:00:00+00:00")
        self.assertIn("East 70", df.evidence.iloc[-1]["sales"][0]["quote"])
        self.assertEqual(self.feature.run(**self.plan).attrs["usage"]["calls"], 0)
        self.assertEqual(self.reader.call_count, 3)
        other = TableFeature("regions", "Sales by region", dict(region=str, sales=int), key="region", db=self.path)
        with self.assertRaisesRegex(ValueError, "differently"):
            other.run(**self.plan)

    def test_invalid_cells_and_unsupported_citations_never_save_part_of_a_table(self):
        for bad in (self.reply(refs=(2,)), self.reply(refs=()), self.reply().replace('"East"', '" west "'),
                    self.reply().replace('80,', 'true,'), self.reply().replace('"sales"', '"extra"')):
            self.reader.return_value = bad
            with self.assertRaises(RuntimeError):
                self.feature.run(**self.plan)
            with RecordStore(self.path, read_only=True) as store:
                self.assertFalse(store.feature_values("regions").values)

    def test_composite_key_missing_cells_and_unknown_tables(self):
        feature = TableFeature("items", "Item sales", dict(area=str, item=int, shipped=bool, opened=date),
                               key=["area", "item"], db=self.path)
        self.reader.return_value = json.dumps(dict(period="FY2023", rows=[
            dict(area=["A", [1]], item=[i, [1]], shipped=[False, [1]], opened=None) for i in [1, 2]]))
        sample = feature.preview(ciks=[123], as_of="2024-03-31")
        self.assertEqual(sample.item.tolist(), [1, 2])
        self.assertTrue(sample.opened.isna().all())
        self.assertNotIn("opened", sample.evidence.iloc[0])
        self.reader.return_value = '{"rows": []}'
        result = feature.run(**self.plan)
        self.assertEqual(len(result), 5)
        self.assertTrue(result.item.isna().all())
        self.assertTrue(result.available.isna().all())

    def test_cell_passage_numbers_survive_deduplication_and_resume(self):
        def split(db, doc, queries, **kw):
            body = db.read_source_text(doc.id).encode()
            cuts = [0, body.index(b" in"), body.index(b"East"), len(body)]
            return [(a, b, body[a:b].decode()) for a, b in zip(cuts, cuts[1:])]

        self.reader.return_value = json.dumps(dict(period="FY2023", rows=[
            dict(region=["East", [3]], sales=[80, [3, 2, 3]])]))
        with patch("stated.single_reading.excerpt", split):
            preview = self.feature.preview(ciks=[123], as_of="2024-03-31")
            df = self.feature.run(**(self.plan | dict(end="2024-03-31")))
        evidence = df.evidence.iloc[0]
        self.assertEqual(evidence, preview.evidence.iloc[0])
        self.assertEqual([c["quote"] for c in evidence["region"]], ["East 80, West 20."])
        self.assertEqual([c["quote"] for c in evidence["sales"]], [" in € millions.\n", "East 80, West 20."])
        with RecordStore(self.path, read_only=True) as store:
            for c in evidence["sales"]:
                self.assertEqual(c["quote"], store.read_source_text(
                    c["source_id"], start_byte=c["start_byte"], end_byte=c["end_byte"]))

    def test_bad_schema(self):
        for columns, key in [({}, "area"), (dict(area=str), "other"), (dict(date=str), "date"),
                             (dict(area=list), "area")]:
            with self.assertRaises(ValueError):
                TableFeature("example", "Example", columns, key=key)

    def test_saved_table_filters_lags_and_period_matched_arithmetic(self):
        import pandas as pd
        from stated import Feature

        self.reader.side_effect = [self.reply(), self.reply(2024, 70)]
        df = self.feature.run(**self.plan)
        east = self.feature.sum("sales", where={"region": "East"}) / self.feature.sum("sales")
        delta = (east - east.lag()).compute("delta")
        self.assertEqual(len(delta), 2)
        self.assertTrue(pd.isna(delta.delta.iloc[0]))
        self.assertAlmostEqual(delta.delta.iloc[1], -.1)
        self.assertEqual({v["id"] for v in delta.inputs.iloc[-1]}, set(df.reading))
        self.assertEqual(delta.delta_available.iloc[1], df.available.iloc[-1])
        self.assertEqual(len(east.compute("share", as_of="2025-01-31")), 1)
        total = Feature.from_table("total", pd.DataFrame([
            dict(cik=123, period="FY2024", available="2025-04-01T16:00:00Z", total=200)]))
        values = (east * total).compute("scaled")
        self.assertEqual(values.scaled.dropna().tolist(), [140])
        self.assertEqual(values.scaled_available.iloc[-1], pd.Timestamp("2025-04-01T16:00:00Z"))
        hhi = self.feature.reduce(lambda t: ((t.sales / t.sales.sum()) ** 2).sum())
        self.assertAlmostEqual(hhi.compute("hhi").hhi.iloc[-1], .58)
        self.assertEqual(self.reader.call_count, 2)

    def test_missing_row_or_cell_stays_unknown(self):
        self.reader.side_effect = [self.reply().replace("[80, [1]]", "null"), '{"rows":[]}']
        self.feature.run(**self.plan)
        self.assertTrue(self.feature.sum("sales").compute("amount").amount.isna().all())
        absent = self.feature.sum("sales", where={"region": "North"})
        self.assertTrue(absent.compute("amount").amount.isna().all())
        for bad in [lambda t: t.sales, lambda t: "80", lambda t: float("inf")]:
            with self.assertRaises(ValueError):
                self.feature.reduce(bad).compute("bad")
        with self.assertRaises(ValueError):
            self.feature.sum("region")
        with self.assertRaises(ValueError):
            self.feature.sum("sales", where={"typo": "East"})

    def test_row_join_respects_period_cutoff_and_cardinality(self):
        import pandas as pd
        from stated import join_tables

        self.reader.side_effect = [self.reply(), '{"rows":[]}']
        left = self.feature.run(**self.plan)
        right = pd.DataFrame([dict(cik=123, date="2024-03-31", period="FY2023", region="East",
                                   available="2024-03-10T14:00:00Z", cost=20)])
        result = join_tables(left, right, on="region")
        self.assertEqual((result.sales - result.cost).tolist(), [60])
        self.assertEqual(result.available[0], pd.Timestamp("2024-03-10T14:00:00Z"))
        for change in [dict(period="FY2022"), dict(cik=124), dict(date="2025-03-31"), dict(region=None)]:
            self.assertTrue(join_tables(left, right.assign(**change), on="region").empty)
        for change in [dict(available="2024-04-01T00:00:00Z"), dict(available="2024-02-01")]:
            with self.assertRaises(ValueError):
                join_tables(left, right.assign(**change), on="region")
        with self.assertRaises(ValueError):
            join_tables(left, pd.concat([right, right]), on="region")

    def test_reject_out_of_vocabulary_label_and_retry(self):
        for invalid in ([], ["East", "East"], ["West", 0], [""]):
            with self.assertRaises(ValueError):
                TableFeature("directions", "Sales", {"region": invalid}, key="region")
        feature = TableFeature("directions", "Sales", dict(region=["East", "West"], sales=float),
                               key="region", db=self.path)
        self.reader.side_effect = [self.reply().replace("East", "Eastern division"), self.reply()]
        rows = feature.run(**(self.plan | dict(end="2024-03-31")))
        self.assertEqual(self.reader.call_count, 2)
        self.assertEqual(rows.region.tolist(), ["East", "West"])
        east = feature.sum("sales", where={"region": "East"}).compute("east")
        self.assertEqual(east.east.item(), 80)
