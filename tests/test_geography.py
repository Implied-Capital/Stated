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

    def test_growth_separates_dollar_changes_from_changes_in_share(self):
        import pandas as pd
        from stated import align_returns

        first, total = self.data(us=50)
        last, check = self.data(2024, us=60)
        last.sales *= 2
        check.sales *= 2
        rows = pd.concat([last.assign(url="new"), first.assign(url="old")]).assign(unit="USD millions")
        result = geographic_exposure(rows, pd.concat([check, total]), country="China")
        self.assertEqual(result.growth_status.tolist(), ["missing_prior", "ok"])
        new = result.iloc[1]
        self.assertAlmostEqual(new.international_change, -.1)
        self.assertAlmostEqual(new.international_contribution, .3)
        self.assertAlmostEqual(new.home_contribution, .7)
        self.assertEqual(new.sales_growth, 1)
        self.assertEqual(new.prior_url, "old")
        self.assertEqual(new.international_contribution_available, new.available)
        self.assertTrue(pd.isna(result.international_contribution_available.iloc[0]))
        market = pd.DataFrame(dict(date=["2025-04-01", "2025-04-02"], start_date=["2025-03-31", "2025-04-01"],
                                   cik=7, **{"return": [.01, .02]}))
        aligned = align_returns(result, market, feature="international_contribution")
        self.assertTrue(pd.isna(aligned.exposure.iloc[0]))
        self.assertAlmostEqual(aligned.exposure.iloc[1], .3)

    def test_missing_or_changed_units_prevent_growth_but_not_share_changes(self):
        import pandas as pd

        first, total = self.data()
        last, check = self.data(2024, us=0)
        for unit in [None, "USD thousands", "EUR millions", ""]:
            rows = pd.concat([first.assign(unit="USD millions"), last.assign(unit=unit)])
            frame = geographic_exposure(rows, pd.concat([total, check]), country="US")
            self.assertEqual(frame.growth_status.iloc[-1], "unit")
            self.assertEqual(frame.international_change.iloc[-1], .5)
            self.assertTrue(frame.sales_growth.isna().all())
        rows = first.assign(unit=["USD", "EUR", "USD", "USD"])
        self.assertEqual(geographic_exposure(rows, total, country="US").status.item(), "unit")

    def test_country_growth_does_not_need_home_country_and_stops_on_unknown(self):
        import pandas as pd

        first, t1 = self.data()
        last, t2 = self.data(2024)
        last.sales *= 1.2
        t2.sales *= 1.2
        rows = pd.concat([first, last]).replace({"U.S. (1)": "North America"}).assign(unit="USD millions")
        totals = pd.concat([t1, t2])
        output = geographic_exposure(rows, totals, country="China (including Hong Kong)")
        self.assertTrue(output.home_contribution.isna().all())
        self.assertAlmostEqual(output.country_contribution.iloc[-1], .05)
        self.assertAlmostEqual(output.rest_of_world_contribution.iloc[-1], .15)
        self.assertTrue(geographic_exposure(rows, totals, country="China").country_contribution.isna().all())
        rows.loc[rows.period == "FY2024", "basis"] = "origin"
        result = geographic_exposure(rows, totals, country="China (including Hong Kong)")
        self.assertTrue(result.country_contribution.isna().all())
        self.assertTrue(result.country_change.isna().all())
        self.assertEqual(result.growth_status.iloc[-1], "basis")
