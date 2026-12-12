from datetime import date, timedelta
import json
import unittest

try:
    import numpy as np
    import scipy
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast, Session
    from stated.risk.monthly import market_covariances, variance_multipliers
    from stated.risk.tails import portfolio_risk


@unittest.skipIf(np is None, "install the risk extra")
class MonthlyTests(unittest.TestCase):
    def test_reversion_leverage_and_coverage(self):
        native = np.full(220, .0021)
        loss = np.full(220, .01)
        loss[1::2] *= -1
        decline = loss.copy()
        decline[180] = .04
        gain = loss.copy()
        gain[180] = -.04
        down, _ = variance_multipliers(decline, native)
        up, _ = variance_multipliers(gain, native)
        np.testing.assert_equal(down[:180], up[:180])
        self.assertGreater(down[180], up[180])
        self.assertLess(down[-1] - up[-1], down[180] - up[180])
        loss[190] = np.nan
        native[191] = 0
        common, specific = variance_multipliers(loss, native)
        self.assertTrue(np.isnan(common[:125]).all())
        self.assertTrue(np.isnan(common[190:192]).all())
        self.assertTrue(np.isfinite(specific[192:]).all())

    def test_signed_market_projection_and_point_in_time_calibration(self):
        sessions, forecasts = [], []
        names = ("A", "B", "C")
        # Two matching loadings for an exact market-neutral spread.
        for i, (a, b, c) in enumerate(np.random.default_rng(5).normal(0, .01, size=(1070, 3))):
            close = (date(1998, 1, 1) + timedelta(days=i)).isoformat() + "T21:00:00Z"
            returns = {"A": (a+b, close), "B": (a-b, close), "C": (a+c, close)}
            sessions.append(Session(close, names, None, returns, {}))
            for h in (1, 21):
                f = Forecast(close, h, names, ("m",), ("market",), np.array([[1.], [1.], [.4]]),
                             np.array([[.0001*h]]), np.full(3, .0001*h), {}, {},
                             ((np.array([0, 1]), np.array([[1., .4], [.4, 1.]])),))
                forecasts.append(f)
        np.testing.assert_allclose(market_covariances(f), f.covariance().mean(axis=1))
        books = {"long": {"A": 1.}, "short": {"A": -1.}, "spread": {"A": .5, "B": -.5}}
        full = portfolio_risk(forecasts, sessions, books)
        direct = portfolio_risk(forecasts, sessions, books, monthly_dynamics=False)
        self.assertEqual(full["long"][1], direct["long"][1])
        self.assertEqual(full["long"][21][0], direct["long"][21][0])
        # The historical prior must not enter the 1999 forecasts even when fitted.
        self.assertTrue(full["long"][21][729].fitted)
        self.assertEqual(full["long"][21][:730], direct["long"][21][:730])
        self.assertGreater(full["long"][21][730].monthly_weight, 0)
        x, y = (full[b][21][-1] for b in ("long", "short"))
        self.assertGreater(x.monthly_weight, 0)
        self.assertGreater(x.calibrated, 0)
        self.assertAlmostEqual(full["spread"][21][-1].market_correlation, 0)
        self.assertAlmostEqual(x.market_correlation, -y.market_correlation)
        self.assertAlmostEqual(x.probability(.15), 1-y.probability(-.15))
        self.assertEqual(x.variance, direct["long"][21][-1].variance)
        self.assertEqual(x.df, direct["long"][21][-1].df)
        self.assertNotEqual(x.tail(.99), direct["long"][21][-1].tail(.99))
        json.dumps(x.export(), allow_nan=False)
        sessions[1030].returns["A"] = (900., sessions[1031].close)
        sessions[1031].returns["B"] = (-.8, sessions[1031].close)
        prefix = portfolio_risk(forecasts[:2060], sessions[:1030], books)
        changed = portfolio_risk(forecasts, sessions, books)
        for book in books:
            self.assertEqual(full[book][21][:1030], prefix[book][21])
            self.assertEqual(full[book][21][:1030], changed[book][21][:1030])
        self.assertEqual(changed["long"][21][1030].monthly_weight, 0.)

    def test_cluster_uses_outcome_dates_and_original_calendar_offsets(self):
        from datetime import datetime
        from stated.risk.scoring import _overlap_checks

        closes = [datetime(2020, 1, 1) + timedelta(days=i) for i in range(100)]
        # The third window overlaps the second but not the first. The last
        # starts exactly where the third ends, so no realized moves coincide.
        windows = [(0, .01), (20, .02), (21, 0.), (40, .03), (61, .04)]
        check = _overlap_checks(windows, 21, closes)
        self.assertEqual(check["groups"], 2)
        self.assertEqual(check["largest"]["breaches"], 3)
        self.assertEqual(check["largest"]["first"], "2020-01-02")
        self.assertEqual(check["largest"]["last"], "2020-03-02")
        self.assertAlmostEqual(check["largest"]["share"], .6)
        self.assertEqual(check["offsets"], 3)
        self.assertEqual((check["min_rate"], check["max_rate"]), (.5, 1.))
        self.assertIsNone(_overlap_checks([], 21, closes)["min_rate"])
        self.assertIsNone(_overlap_checks([(8, 0.)], 21, closes)["largest"])
