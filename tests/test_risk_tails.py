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

    def test_calibrated_quantiles_and_es_across_probability_bins(self):
        from stated.risk.tail_calibration import EDGES
        # Strongly suppress losses so that the 90% quantile crosses the mode.
        masses = np.diff(EDGES) * np.linspace(.05, 2., len(EDGES)-1)
        base = Loss(.0001, .01, 5., -.7, 1200)
        law = replace(base, mass=tuple(masses / masses.sum()))
        for c in (.90, .95, .99, .999):
            q, es = law.tail(c)
            self.assertAlmostEqual(law.probability(q), 1-c)
            # Integrate across every kink of the calibrated survival curve.
            points = [q] + [base.tail(1-p)[0] for p in reversed(EDGES[1:4]) if base.tail(1-p)[0] > q]
            points.append(np.inf)
            excess = sum(quad(law.probability, a, b, epsabs=1e-12)[0] for a, b in zip(points, points[1:]))
            self.assertAlmostEqual(q + excess/(1-c), es, places=8)
            identity = replace(base, mass=tuple(np.diff(EDGES)))
            np.testing.assert_allclose(identity.tail(c), base.tail(c))
        with self.assertRaises(ValueError):
            replace(law, mass=(1.,))

    def test_conditional_calibration_uses_only_matured_forecasts(self):
        from stated.risk.tail_calibration import calibrate, market_signals
        rng = np.random.default_rng(3)
        market = rng.normal(size=1800)
        loss = rng.standard_t(6, len(market)) * .008
        loss[1:] += .006 * market[:-1]
        daily = np.full(len(loss), .01)
        signals = market_signals(market, np.arange(len(loss)) % 5 == 0)
        for h in (1, 21):
            base = [Loss(.0001*h, .01*np.sqrt(h), 6., 0., 500)] * len(loss)
            full = list(calibrate(base, loss, daily, signals, h))
            # At t=504 only the one-day path has 504 completed observations.
            self.assertEqual(full[504].calibrated, 504 if h == 1 else 0)
            self.assertEqual(full[630].calibrated, 631-h)
            original = loss.copy()
            original[1270:] = 1e4
            changed = list(calibrate(base, original, daily, signals, h))
            self.assertEqual(full[:1270], changed[:1270])
            if h == 1:
                self.assertGreater(full[-1].calibration_weight, .5)
                p = np.array([x.probability(.02) for x in full])
                self.assertGreater(p[market>1].mean(), 2 * p[market < -1].mean())
                self.assertNotEqual(full[-1].tail(.99), base[-1].tail(.99))

    def test_selloff_checks_use_past_market_and_future_book_on_matched_dates(self):
        from stated.risk.scoring import compare, Evaluation
        sessions, forecasts = [], []
        for i, r in enumerate([0., -.01, -.01, -.01, -.01, -.01, -.08]):
            close = f"2026-01-{i+1:02d}T21:00:00Z"
            sessions.append(Session(close, ("A",), None, {"A": (r, close)}, {}))
            for h in (1, 21):
                forecasts.append(Forecast(close, h, ("A",), ("m",), ("market",), np.ones((1, 1)),
                                          np.array([[.0001]]), np.zeros(1), {}, {}))
        books = {"long": {"A": 1.}}
        paths = portfolio_risk(forecasts, sessions, books)
        law = paths["long"][1][5]
        q, es = law.tail(.99)
        exported = law.export()
        for percent, p in exported["loss_probabilities"].items():
            self.assertAlmostEqual(p, law.probability(int(percent)/100))

        def checks():
            result = compare(forecasts, forecasts, sessions, Evaluation("2026-01-04", "2026-01-07"),
                             portfolios=books, tails={"baseline": paths, "candidate": paths})
            json.dumps(result, allow_nan=False)
            return result["1"]["portfolios"]["tails"][0]

        row = checks()
        self.assertEqual(row["paired"], 3)
        self.assertEqual(row["stress"]["paired"], 1)
        self.assertEqual(row["stress"]["breaches"], 1)
        self.assertAlmostEqual(row["stress"]["excess_ratio"], (.08-q)/(.01*(es-q)))
        # The outcome is available for scoring but was unknown for the stress signal.
        sessions[3].returns["A"] = (-.01, sessions[4].close)
        row = checks()
        self.assertEqual(row["breaches"], 1)
        self.assertEqual(row["stress"]["paired"], 0)
        self.assertIsNone(row["stress"]["excess_ratio"])

    def test_evidence_keeps_overlapping_windows_and_missing_losses_separate(self):
        from stated.risk.scoring import _loss_checks, _underestimation_e
        # A single crash appears in 21 monthly windows. Each offset sees it once.
        hit = (True, 100.)
        single = _underestimation_e([(0, *hit)], 1)
        cluster = [(i, *hit) for i in range(21)]
        self.assertAlmostEqual(_underestimation_e(cluster, 21), single)
        self.assertGreater(_underestimation_e(cluster, 1), 1e10)
        self.assertAlmostEqual(_underestimation_e([(20, *hit)], 21), (20 + single)/21)
        # Stress dates 21 closes apart belong to one path even with a gap.
        double = _underestimation_e([(0, *hit), (1, *hit)], 1)
        self.assertAlmostEqual(_underestimation_e([(2, *hit), (23, *hit)], 21), (20 + double)/21)
        no_hit = _underestimation_e([(0, False, 0.)], 1)
        self.assertAlmostEqual(.99 * no_hit + .01 * single, 1.)
        self.assertLessEqual(_underestimation_e(cluster*100, 1), 1.001e100)
        law = Loss(.0001, .01, 6., 0., 260)
        check = _loss_checks([(0, law, .1), (1, law, np.nan)], 1)
        self.assertEqual(check["paired"], 1)
        self.assertEqual(check["missing"], 1)
        self.assertLess(check["underestimation_e"], _loss_checks([(0, law, .1)], 1)["underestimation_e"])
