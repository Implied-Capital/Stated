from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import align_returns, factor_returns


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class ReturnsTests(unittest.TestCase):
    def setUp(self):
        import pandas as pd

        self.pd = pd
        self.run = pd.DataFrame({
            "date": pd.to_datetime(["2025-03-31"] * 5),
            "cik": ["0000000001", "0000000002", "0000000003", "0000000004", "0000000005"],
            "share": pd.array([0, .1, .4, .7, None], dtype="Float64"),
            "share_available": pd.to_datetime(["2025-03-31T22:00:00Z"] * 5),
        })
        self.returns = pd.DataFrame({
            "date": "2025-04-02", "start_date": "2025-04-01", "cik": [1, 2, 3, 4, 5, 6],
            "return": [.01, .012, .018, .024, 1., 1.],
        })

    def test_csv_and_frame_same_slope_and_coverage(self):
        daily = factor_returns(self.run, self.returns)
        day = daily.iloc[0]
        self.assertEqual((day.eligible, day.covered, day.used), (6, 4, 4))
        self.assertAlmostEqual(day.factor_return, .02)
        self.assertAlmostEqual(day.incremental_r2, 1.)
        self.assertIsNone(day.failure)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "returns.csv"
            self.returns.to_csv(path, index=False)
            self.pd.testing.assert_frame_equal(daily, factor_returns(self.run, path))
        self.assertNotIn("exposure", self.returns)
        self.assertEqual(self.returns.cik.iloc[0], 1)

    def test_previous_session_is_market_wide_and_cutoff_must_have_ended(self):
        # The Monday reading includes an after-close filing. The first eligible
        # interval starts on Tuesday, even for a company with no Tuesday return.
        returns = self.pd.DataFrame({"date": ["2025-04-02", "2025-03-31", "2025-04-01", "2025-03-28"],
                                     "cik": [2, 2, 1, 1], "return": [.01, .02, .03, None]})
        panel = align_returns(self.run, returns)
        self.assertEqual(panel.start_date.dt.day.tolist(), [28, 31, 1])
        self.assertEqual(panel.exposure.isna().tolist(), [True, True, False])
        self.assertEqual(panel.exposure.iloc[-1], .1)
        self.assertEqual(panel.cutoff.iloc[-1], self.run.date.iloc[0])
        self.assertEqual(panel.evidence_at.iloc[-1], self.run.share_available.iloc[0])

    def test_new_unknown_and_missing_evidence_supersede_earlier_readings(self):
        later = self.run.iloc[:2].copy()
        later["date"] = self.pd.Timestamp("2025-04-01")
        later.loc[0, "share"] = None
        later.loc[1, "share_available"] = None
        runs = self.pd.concat([later, self.run])
        returns = self.returns.assign(date="2025-04-07", start_date="2025-04-04")
        returns.loc[3, "return"] = None
        day = factor_returns(runs, returns).iloc[0]
        self.assertEqual((day.eligible, day.covered, day.used), (6, 2, 1))
        self.assertEqual(day.failure, "insufficient_observations")
        self.assertTrue(self.pd.isna(day.factor_return))

    def test_share_classes_and_controls(self):
        market = self.returns.assign(security_id=list("abcdef"), sector=[0, 1, 0, 1, 1, 0])
        market.loc[4, ["cik", "return"]] = [1, .01]
        market["return"] += .003 * market.sector
        day = factor_returns(self.run, market, controls=["sector"]).iloc[0]
        self.assertEqual(day.used, 5)
        self.assertAlmostEqual(day.factor_return, .02)
        with self.assertRaisesRegex(ValueError, "security_id"):
            align_returns(self.run, market.drop(columns="security_id"))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            align_returns(self.run, market.assign(security_id="A"))

    def test_invalid_data_fails_before_fitting(self):
        for frame, message in (
            (self.returns.rename(columns={"cik": "ticker"}), "cik"),
            (self.returns.assign(cik="ABC"), "CIK"),
            (self.returns.assign(cik=range(10, 16)), "match"),
            (self.returns.assign(date="04/02/25"), "YYYY-MM-DD"),
            (self.returns.assign(start_date="2025-04-02"), "start_date"),
            (self.returns.drop(columns="start_date"), "preceding"),
            (self.returns.assign(**{"return": float("inf")}), "finite"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                factor_returns(self.run, frame)
        with self.assertRaisesRegex(ValueError, "per CIK"):
            factor_returns(self.pd.concat([self.run, self.run]), self.returns)
        with self.assertRaisesRegex(ValueError, "later"):
            factor_returns(self.run.assign(share_available="2025-04-01T00:00:00Z"), self.returns)
        with self.assertRaisesRegex(ValueError, "control"):
            factor_returns(self.run, self.returns, controls=["return"])

    def test_mixed_offsets_blank_and_ambiguous_publication_times(self):
        stamps = ["2025-03-31T22:00:00Z", "2025-04-01T01:00:00+03:00", None,
                  "2025-03-31T22:00:00Z", "2025-03-31T12:00:00-05:00"]
        panel = align_returns(self.run.assign(share_available=stamps), self.returns)
        self.assertEqual(panel.evidence_at.iloc[0], panel.evidence_at.iloc[1])
        self.assertTrue(self.pd.isna(panel.exposure.iloc[2]))
        for value in ["2025-03-31", "2025-03-31T18:00:00", self.pd.Timestamp("2025-03-31")]:
            with self.assertRaisesRegex(ValueError, "time zones"):
                align_returns(self.run.assign(share_available=value), self.returns)

    def test_control_overlap_uses_the_same_complete_rows_as_the_fit(self):
        import numpy as np

        market = self.returns.assign(size=[.2, .1, .3, .6, 99, 10])
        result = factor_returns(self.run, market, controls="size").iloc[0]
        self.assertEqual(result.used, 4)
        self.assertAlmostEqual(result.overlap_r2, np.corrcoef([0, .1, .4, .7], [.2, .1, .3, .6])[0, 1] ** 2)
