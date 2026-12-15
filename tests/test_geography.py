from importlib.util import find_spec
import unittest

from stated import geographic_exposure


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class GeographyTests(unittest.TestCase):
    @staticmethod
    def data(year=2023, us=50, basis="billing"):
        import pandas as pd

        key = dict(cik=7, date=f"{year+1}-03-31", period=f"FY{year}")
        stamp = f"{year+1}-02-01T15:00:00Z"
        rows = pd.DataFrame([dict(**key, available=stamp, reading=str(year), area=label, sales=value, basis=basis)
                             for label, value in [("U.S. (1)", us), ("China (including Hong Kong)", 25),
                                                  ("Other", 75-us), ("Total", 100)]])
        totals = pd.DataFrame([dict(**key, sales_available=stamp, sales=100)])
        return rows, totals

    def test_shares_and_prior_fiscal_year(self):
        import pandas as pd

        first, total = self.data()
        last, second = self.data(2024, 40)
        rows = pd.concat([last, first, first.assign(date="2024-12-31")])
        totals = pd.concat([second, total])
        output = geographic_exposure(rows, totals, country="China")
        self.assertEqual(output.status.tolist(), ["ok"] * 3)
        self.assertTrue(output.country_share.isna().all())
        self.assertEqual(output.international_share.tolist(), [.5, .5, .6])
        self.assertEqual(output.area_concentration.iloc[0], .375)
        self.assertAlmostEqual(output.international_change.dropna().item(), .1)
        self.assertEqual(output.prior_reading.iloc[-1], "2023")
        regional = first.replace({"U.S. (1)": "Americas"})
        result = geographic_exposure(regional, total, country="China (including Hong Kong)")
        self.assertEqual(result.country_share.item(), .25)
        self.assertTrue(result.international_share.isna().all())

    def test_change_requires_comparable_prior(self):
        import pandas as pd

        first, total = self.data()
        for newer, check in (self.data(2025), self.data(2024, basis="headquarters"), self.data(2024, basis=None)):
            result = geographic_exposure(pd.concat([newer, first]), pd.concat([total, check]), country="China")
            self.assertTrue(result.international_change.isna().all())
        rows, totals = self.data(basis="unspecified")
        last, second = self.data(2024, basis="unspecified")
        output = geographic_exposure(pd.concat([rows, last]), pd.concat([totals, second]), country="China")
        self.assertTrue(output.international_change.isna().all())

    def test_withhold_unreconciled_readings(self):
        import pandas as pd

        rows, totals = self.data()
        for group, check, status in [
            (rows, totals.assign(sales=130), "scope"),
            (rows, totals.assign(cik=8), "unverified"),
            (rows, totals.assign(period="FY2022"), "unverified"),
            (rows, totals.assign(date="2025-03-31"), "unverified"),
            (rows, totals.assign(sales_available="2024-02-02T15:00:00Z"), "unverified"),
            (rows.iloc[1:], totals, "gap"),
            (rows.assign(basis=["billing", "origin", "billing", "billing"]), totals, "basis"),
            (rows.assign(basis=pd.NA), totals, "basis"),
            (rows.assign(sales=[50, None, 25, 100]), totals, "incomplete"),
            (rows.replace({"Other": "United States"}), totals, "overlap"),
            (rows.assign(area=None, sales=None, period=None, available=None).iloc[:1], totals, "missing"),
        ]:
            output = geographic_exposure(group, check, country="US")
            self.assertEqual(output.status.item(), status)
            self.assertTrue(output[["country_share", "area_concentration", "international_share"]].isna().all().all())
        for bad in (rows.assign(available="2024-04-01T00:00:00Z"), rows.assign(available="2024-02-01"),
                    rows.assign(period="FY2023Q1"), rows.assign(source=["a", "b", "b", "a"])):
            with self.assertRaises(ValueError):
                geographic_exposure(bad, totals, country="China")

    def test_amounts_must_appear_in_their_own_citations(self):
        rows, totals = self.data()
        rows["evidence"] = [{"sales": [{"quote": text}]} for text in ["150.4", "25", "25", "100"]]
        self.assertEqual(geographic_exposure(rows, totals, country="US").status.item(), "citation")
        rows.evidence[0]["sales"][0]["quote"] = "$50.0"
        self.assertEqual(geographic_exposure(rows, totals, country="US").country_share.item(), .5)
        totals["inputs"] = [[dict(id="abc", evidence=[dict(source_id="a", quote="101")])]]
        self.assertEqual(geographic_exposure(rows, totals, country="US").status.item(), "citation")
        self.assertEqual(geographic_exposure(rows.assign(source="b"), totals, country="US").status.item(), "unverified")

    def test_consolidated_sales_from_an_import_and_reported_zero(self):
        from stated import Feature

        rows, totals = self.data(us=0)
        source = totals.rename(columns={"sales_available": "available"})
        checks = Feature.from_table("sales", source).compute("sales")
        result = geographic_exposure(rows, checks, country="United States")
        self.assertEqual(result.country_share.item(), 0)
        self.assertEqual(result.international_share.item(), 1)
