from importlib.util import find_spec
import unittest

from stated import Feature


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class DerivedTests(unittest.TestCase):
    def table(self, *rows):
        import pandas as pd

        return Feature.from_table("sales", pd.DataFrame(rows, columns=["cik", "period", "available", "sales"]))

    def test_prior_period_revisions_and_cutoffs(self):
        import pandas as pd

        sales = self.table((1, "FY2024Q4", "2025-01-20T00:00Z", 10),
                           (1, "FY2025Q1", "2025-03-31T00:00Z", 20),
                           (1, "FY2025Q1", "2025-04-01T00:00Z", 18),
                           (1, "FY2024Q4", "2025-04-02T00:00Z", 13),
                           (1, "FY2025Q3", "2025-09-30T00:00Z", 25),
                           (2, "FY2025Q1", "2025-03-31T00:00Z", 30))
        delta = sales - sales.lag(1)
        df = delta.compute("change")
        self.assertEqual(df.change.dropna().tolist(), [10, 8, 5])
        self.assertEqual(df.period.iloc[3], "FY2025Q1")
        self.assertEqual([i["row"] for i in df.inputs.iloc[3]], [3, 4])
        pd.testing.assert_frame_equal(df[df.date <= "2025-04-01"].reset_index(drop=True),
                                      delta.compute("change", as_of="2025-04-01"))
        self.assertTrue(delta.compute("change", as_of="2024-12-31").empty)

    def test_latest_known_same_day_quarterly_yoy_and_unknowns(self):
        sales = self.table((1, "FY2024Q2", "2024-07-15T00:00Z", 20),
                           (1, "FY2025Q2", "2025-07-15T19:00-06:00", 30),
                           (1, "FY2025Q2", "2025-07-16T00:00Z", 40),
                           (1, "FY2025Q2", "2025-07-17T00:00Z", None),
                           (1, "FY2026Q2", "2026-07-15T00:00Z", 48))
        frame = sales.yoy().compute("growth")
        self.assertEqual(frame.growth.dropna().tolist(), [.5])
        self.assertEqual(len(frame), 4)
        self.assertEqual(str(frame.growth_available.iloc[1]), "2025-07-16 01:00:00+00:00")
        self.assertTrue(frame.growth_available.iloc[2:].isna().all())

    def test_no_stale_joins_across_periods_or_calendars(self):
        sales = self.table((1, "FY2024", "2025-01-01T00:00Z", 0),
                           (1, "FY2025", "2025-12-01T00:00Z", 10))
        other = self.table((1, "FY2024", "2025-01-01T00:00Z", 3),
                           (1, "CY2025", "2025-12-02T00:00Z", 2))
        self.assertEqual((sales + other).compute("total").total.dropna().tolist(), [3])
        self.assertTrue(sales.yoy().compute("growth").growth.isna().all())
        self.assertTrue((1 / sales).compute("ratio").ratio.isna().iloc[0])

    def test_input_errors(self):
        row = (1, "FY2024", "2025-01-01T00:00Z", 20)
        with self.assertRaisesRegex(ValueError, "Duplicate release"):
            self.table(row, (1, "fiscal year 2024", "2024-12-31T18:00-06:00", 24))
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.table((1, "FY2024", "2025-01-01", 20))
        with self.assertRaisesRegex(ValueError, "period"):
            self.table((1, "latest", "2025-01-01T00:00Z", 20))
        with self.assertRaisesRegex(ValueError, "positive"):
            self.table(row).lag(-1)
        with self.assertRaisesRegex(ValueError, "name"):
            self.table(row).compute("date")
