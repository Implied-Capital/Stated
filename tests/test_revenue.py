from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import align_returns, revenue_quality


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class RevenueTests(unittest.TestCase):
    def reports(self, *cases):
        import pandas as pd
        row = dict(date="2025-03-31", available="2025-02-14T20:30:00Z", period="FY2024",
                   sales=216, sales_prior=200, source="filing")
        return pd.DataFrame([dict(row, cik=i) | case for i, case in enumerate(cases, 1)])

    def test_signed_contributions_and_comparable_statements(self):
        row = revenue_quality(self.reports(dict(
            price_usd=24, volume=-3, currency=-2, acquisitions=2, divestitures=-1,
            inventory=48, inventory_prior=40, gross_profit=72, cost_of_sales_prior=140))).iloc[0]
        self.assertEqual(row.bridge_status, "balanced")
        self.assertAlmostEqual(row.unexplained_growth, 0)
        self.assertAlmostEqual(row.growth_ex_price, -.04)
        self.assertAlmostEqual(row.pricing_dependence, 1)
        self.assertAlmostEqual(row.gross_margin_change, 72 / 216 - .3)
        self.assertAlmostEqual(row.inventory_sales_gap, .12)
        self.assertAlmostEqual(row.inventory_volume_gap, .23)
        self.assertAlmostEqual(row.inventory_days_change, 365 * (48 / 144 - 40 / 140))
        self.assertEqual(row.source, "filing")

    def test_embedded_acquisitions_count_once(self):
        data = revenue_quality(self.reports(
            dict(price=5, volume=3, acquisitions=2, volume_includes_acquisitions=1),
            dict(price=5, volume=3, volume_includes_acquisitions=1)))
        self.assertEqual(data.bridge_status.tolist(), ["balanced", "overlap"])
        self.assertAlmostEqual(data.volume_contribution[0], .01)
        self.assertAlmostEqual(data.unexplained_growth[0], 0)
        self.assertAlmostEqual(data.pricing_dependence[0], 5 / 6)

    def test_missing_combined_and_overlapping_contributions(self):
        data = revenue_quality(self.reports(
            dict(price_mix=7, volume=1), dict(volume_mix=1, price=7), dict(price=8),
            dict(price=5, volume=3, price_mix=5), dict(portfolio=1, acquisitions=1),
            dict(price=4, price_usd=8), dict(price_mix=4, volume_mix=4), {}))
        self.assertEqual(data.bridge_status.tolist(), [
            "balanced", "balanced", "partial", "overlap", "overlap", "overlap", "overlap", "missing"])
        self.assertTrue(data.pricing_dependence.isna().all())
        self.assertTrue(data.loc[[0, 3, 5], "growth_ex_price"].isna().all())
        self.assertTrue(data.loc[3:, "unexplained_growth"].isna().all())
        self.assertTrue(data.loc[[1, 2], "volume_contribution"].isna().all())

    def test_rounding_negative_growth_and_statement_conflicts(self):
        data = revenue_quality(self.reports(
            dict(price=3, volume=3.5), dict(price=3, volume=3.49),
            dict(price=-3, volume=-2, sales=190),
            dict(sales_prior=0, price_usd=12, inventory=5, inventory_prior=0),
            dict(gross_profit=100, cost_of_sales=180, gross_profit_prior=80)))
        self.assertEqual(data.bridge_status.tolist(), ["balanced", "gap", "balanced", "missing", "missing"])
        self.assertAlmostEqual(data.pricing_dependence[0], 3 / 6.5)
        self.assertTrue(data.pricing_dependence[1:].isna().all())
        self.assertTrue(data.loc[3, ["sales_growth", "price_contribution", "inventory_growth"]].isna().all())
        self.assertTrue(data.statement_conflict[4])
        self.assertTrue(data.gross_margin_change.isna().all())

    def segments(self, *rows, cik=1):
        import pandas as pd
        base = dict(cik=cik, date="2025-03-31", available="2025-02-14T15:30:00-05:00",
                    period="FY2024", source="filing")
        return pd.DataFrame([base | row for row in rows])

    def test_roll_up_prior_sales_weights_and_dollars_without_replacing_disclosures(self):
        segments = self.segments(
            dict(segment="A", sales=165, sales_prior=150, price=12, volume=-3, other=1),
            dict(segment="B", sales=51, sales_prior=50, price_usd=-2, volume_usd=3), cik=2)
        panel = self.reports({}, dict(price=5, volume=3), {})
        with TemporaryDirectory() as temp:
            path = Path(temp) / "segments.csv"
            segments.to_csv(path, index=False)
            result = revenue_quality(panel, segments=path)
        self.assertEqual(result.segment_status.tolist(), ["missing", "complete", "missing"])
        self.assertEqual(result.bridge_status.tolist(), ["missing", "balanced", "missing"])
        row = result.iloc[1]
        self.assertAlmostEqual(row.price_contribution, .05)
        self.assertAlmostEqual(row.segment_price_contribution, .08)
        self.assertAlmostEqual(row.segment_volume_contribution, -.0075)
        self.assertAlmostEqual(row.segment_other_contribution, .0075)
        self.assertAlmostEqual(row.segment_unexplained_growth, 0)
        self.assertEqual(row.segment_coverage, 1)
        self.assertEqual(row.segment_price_contribution_available, row.available)
        self.assertTrue(result.segment_price_contribution_available.iloc[[0, 2]].isna().all())

    def test_partial_coverage_does_not_extrapolate_or_turn_mix_into_price(self):
        segments = self.segments(
            dict(segment="Existing", sales=159, sales_prior=150, price_mix=5, volume=1),
            dict(segment="Other", sales=47, sales_prior=50, volume=-6),
            dict(segment="New", sales=10, sales_prior=0))
        result = revenue_quality(self.reports({}), segments=segments)
        self.assertTrue(result[["price_contribution", "pricing_dependence", "segment_price_contribution",
                                "segment_other_contribution"]].isna().all().all())
        row = result.iloc[0]
        self.assertEqual(row.segment_status, "partial")
        self.assertEqual(row.segment_coverage, .75)
        self.assertAlmostEqual(row.segment_current_coverage, 159 / 216)
        self.assertAlmostEqual(row.segment_price_mix_contribution, 7.5 / 200)
        self.assertAlmostEqual(row.segment_volume_contribution, 1.5 / 200)
        self.assertAlmostEqual(row.segment_uncovered_growth, 7 / 200)
        self.assertAlmostEqual(row.segment_unexplained_growth, 0)

    def test_bad_segment_totals_offsetting_gaps_and_incompatible_labels(self):
        first = dict(segment="A", sales=108, sales_prior=100, price=7, volume=1)
        second = dict(first, segment="B")
        for a, b, expected in [
            ({}, dict(sales=118), "unreconciled"), ({}, dict(sales_prior=99), "unreconciled"),
            (dict(price=10), dict(price=4), "gap"), ({}, dict(price_usd=7), "overlap"),
            ({}, dict(price=None, price_mix=7), "incompatible"),
            (dict(volume=None), dict(price=None), "missing"),
        ]:
            with self.subTest(expected=expected):
                data = revenue_quality(self.reports({}), segments=self.segments(first | a, second | b))
                self.assertEqual(data.segment_status[0], expected)
                self.assertTrue(data.segment_volume_contribution.isna().all())
                self.assertTrue(data.segment_coverage.isna().all())

    def test_segments_require_distinct_names_known_sales_and_the_same_filing(self):
        a = dict(segment="Widgets", sales=108, sales_prior=100)
        for change in [dict(period="FY2023"), dict(cik=2), dict(segment=" widgets "), dict(segment=" "),
                       dict(available="2025-02-15T00:00:00Z"), dict(date="2025-06-30"), dict(source="other"),
                       dict(available="2025-04-01T00:00:00Z"), dict(sales_prior=None), dict(sales=-1)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                revenue_quality(self.reports({}), segments=self.segments(a, dict(a, segment="Tools") | change))

    def test_cutoffs_csv_and_alignment(self):
        import pandas as pd
        reports = self.reports(dict(price=5, volume=3))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "annual.csv"
            reports.to_csv(path, index=False)
            result = revenue_quality(path)
        returns = pd.DataFrame(dict(cik=[1]*3, date=["2025-03-31", "2025-04-01", "2025-04-02"],
                                    **{"return": [.01, .02, .03]}))
        panel = align_returns(result, returns, feature="pricing_dependence")
        self.assertEqual(panel.exposure.dropna().tolist(), [.625])
        with self.assertRaisesRegex(ValueError, "one annual"):
            revenue_quality(pd.concat([reports, reports]))
        for update in [dict(available="2025-03-31T23:30:00-04:00"), dict(available="2025-01-01"),
                       dict(available=None), dict(period="FY2024Q2"), dict(volume=float("inf"))]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                revenue_quality(reports.assign(**update))
