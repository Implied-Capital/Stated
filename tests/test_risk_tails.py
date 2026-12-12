from dataclasses import replace
from datetime import date, timedelta
import json
import unittest

try:
    import numpy as np
    from scipy.integrate import quad
    from scipy.stats import t
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast, Session
    from stated.risk.tails import Loss, portfolio_risk


@unittest.skipIf(np is None, "install the risk extra")
class PortfolioTests(unittest.TestCase):
    def test_quantiles_probability_and_integrated_tail(self):
        for skew in (-.7, -.2, 0, .3, .7):
            law = Loss(.0001, .01, 6, skew, 500)
            for c in (.9, .95, .99, .999):
                q, es = law.tail(c)
                self.assertAlmostEqual(law.probability(q), 1 - c)
                self.assertGreater(es, q)
                excess = quad(law.probability, q, np.inf, epsabs=1e-11)[0]
                self.assertAlmostEqual(q + excess / (1 - c), es)
                if not skew:
                    self.assertAlmostEqual(q, .01 * t.ppf(c, 6) * np.sqrt(4/6))
            self.assertAlmostEqual(law.probability(-.01) + replace(law, skew=-skew).probability(.01), 1)
        with self.assertRaises(ValueError):
            law.tail(1.)

    def test_causal_fits_peer_hedge_and_late_observations(self):
        sessions, forecasts = [], []
        draws = np.random.default_rng(42).standard_t(5, (400, 2)) * .01
        for i, (a, b) in enumerate(draws):
            close = (date(2020, 1, 1) + timedelta(days=i)).isoformat() + "T21:00:00Z"
            sessions.append(Session(close, ("A", "B"), None, {"A": (a, close), "B": (b, close)}, {}))
            for h in (1, 21):
                forecasts.append(Forecast(close, h, ("B", "A"), ("m",), ("market",), np.ones((2, 1)),
                                          np.array([[.0002]]), np.array([.0004, .0001]) * (1 if h == 1 else 13),
                                          {}, {}, ((np.arange(2), np.array([[1., .5], [.5, 1.]])),)))
        portfolios = {"spread": {"A": 1., "B": -1.}, "absent": {"C": 1.}}
        sessions[80].returns["A"] = (999., sessions[81].close)
        full = portfolio_risk(forecasts, sessions, portfolios)
        self.assertIsNone(full["absent"][1][-1])
        sessions[80].returns.clear()
        prior = portfolio_risk(forecasts[:758], sessions[:379], portfolios)["spread"]
        for h in (1, 21):
            forecast = forecasts[int(h == 21)]
            w = np.array([-1., 1.])
            self.assertAlmostEqual(prior[h][0].variance, w @ forecast.covariance() @ w)
            self.assertFalse(prior[h][252].fitted)
            last = prior[h][-1]
            self.assertTrue(last.fitted)
            self.assertEqual(last.observations, 379 - 2*h)
            json.dumps(last.export(), allow_nan=False)
            self.assertAlmostEqual(last.tail(.99)[0], full["spread"][h][378].tail(.99)[0])
        with self.assertRaises(ValueError):
            portfolio_risk(forecasts, sessions, {"bad": {"A": True}})
