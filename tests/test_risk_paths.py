from dataclasses import replace
from datetime import date, timedelta
import unittest

try:
    import numpy as np
    from scipy.integrate import quad
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast, Session
    from stated.risk.option_filter import Adjustment
    from stated.risk.path_risk import joint_portfolio_risk, path_risk
    from stated.risk.tails import portfolio_risk
    from stated.risk.volatility_paths import PathLibrary, _paths


@unittest.skipIf(np is None, "install the risk extra")
class PathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(15)
        m = rng.standard_t(6, 4000)
        amp = np.sqrt(1+np.maximum(0., m)**2)
        industry = rng.normal(size=(len(m), 3))*amp[:, None]
        style = rng.normal(size=(len(m), 2))
        cls.library = PathLibrary.fit("1999-12-31T21:00:00Z", m, industry, style)

    def setUp(self):
        self.close = "2019-07-01T20:00:00Z"
        self.f = Forecast(self.close, 21, ("A", "B", "C", "D"), ("M", "I", "S"),
                          ("market", "industry", "style"),
                          np.array([[1., 1., 0.], [1., 0., 1.], [1., 0., -1.], [1., -1., 0.]]),
                          .001*np.array([[2., .4, .1], [.4, 1., 0.], [.1, 0., .5]]),
                          np.full(4, .001), {}, {},
                          ((np.array([0, 1]), np.array([[1., .4], [.4, 1.]])),))
        self.index = {"A": .5, "B": .3, "C": .2}
        self.books = dict(market=self.index, hedge={"A": 1., "B": -1.}, long={"D": 1.},
                          short={"D": -1.})

    def run_model(self, **changes):
        args = dict(forecast=self.f, portfolios=self.books, benchmark=self.index,
                    paths=self.library, common=1., residual=1.)
        return path_risk(**(args | changes))

    def test_covariance_and_conditional_correlation(self):
        model = self.run_model()
        self.assertAlmostEqual(sum(model.mass), 1.)
        np.testing.assert_allclose(model.mass @ model.mean, 0., atol=1e-15)
        second = model.covariance + model.mean[:, :, None]*model.mean[:, None, :]
        w = np.array([[book.get(name, 0.) for name in self.f.securities] for book in self.books.values()])
        np.testing.assert_allclose(np.einsum("s,sij->ij", model.mass, second),
                                   w @ self.f.covariance() @ w.T, atol=1e-13)
        self.assertGreaterEqual(np.linalg.eigvalsh(model.covariance).min(), -1e-13)
        v = model.covariance
        corr = v[:, 0, 2]/np.sqrt(v[:, 0, 0]*v[:, 2, 2])
        self.assertFalse(np.allclose(corr, corr[0]))
        # Condition on unusually large moves of either sign, so dispersion
        # across states also contributes to the stress covariance.
        def combined_correlation(mask):
            mass = model.mass[mask]/model.mass[mask].sum()
            mean = mass @ model.mean[mask]
            c = np.einsum("s,sij->ij", mass, second[mask]) - np.outer(mean, mean)
            return c[0, 2]/np.sqrt(c[0, 0]*c[2, 2])
        extreme = abs(model.mean[:, 0]) > np.sqrt(w[0] @ self.f.covariance() @ w[0])
        self.assertGreater(combined_correlation(extreme), combined_correlation(~extreme))
        self.assertGreater(self.library.parameters[:, 0, 1].std(), 0.)

    def test_leverage_and_no_future_shock_in_initial_variance(self):
        x = np.ones(273)
        x[252] = 4.
        params = .04, .09, .0125
        loss = _paths(x, params, True)[0]
        x[252] = -4.
        gain = _paths(x, params, True)[0]
        self.assertGreater(loss-4, gain+4)
        x[252:] = 0.
        x[-1] = 1.
        self.assertLess(_paths(x, params, True)[0], 1.)

    def test_tilt_preserves_scale_and_quote_does_not_move_index(self):
        f = self.run_model().loss("market")
        rich = Adjustment(self.close, tilt=.1)
        g = self.run_model(adjustment=rich).loss("market")
        self.assertGreater(g.tail(.99)[0], f.tail(.99)[0])
        variance = lambda law: law.mass @ (law.mean**2 + law.scale**2)
        self.assertAlmostEqual(variance(g), variance(f))
        stock = replace(rich, stocks={"A": (.5, 3.)})
        q = self.run_model(adjustment=stock)
        self.assertAlmostEqual(q.loss("market").tail(.99)[0], g.tail(.99)[0])
        self.assertNotAlmostEqual(variance(q.loss("hedge")), variance(self.run_model().loss("hedge")))

    def test_joint_and_integrated_loss(self):
        model = self.run_model(common=1.2, residual=.95)
        law = model.loss("market")
        for level in (.9, .95, .975, .99):
            q, es = law.tail(level)
            self.assertAlmostEqual(law.probability(q), 1-level)
            self.assertAlmostEqual(es, q+quad(law.probability, q, np.inf, epsabs=1e-12)[0]/(1-level))
        self.assertAlmostEqual(model.joint_probability("long", .1, "short", .1), 0.)
        joint = model.joint_probability("market", .08, "long", .1)
        self.assertAlmostEqual(joint, model.joint_probability("long", .1, "market", .08))
        self.assertAlmostEqual(joint+model.joint_probability("market", .08, "short", -.1),
                               law.probability(.08))

    def test_mismatched_dates_and_invalid_books(self):
        for args in [dict(paths=replace(self.library, known="2021-01-01T00:00:00Z")),
                     dict(adjustment=Adjustment("2019-06-30T20:00:00Z")),
                     dict(adjustment=Adjustment(self.close, tilt=.11)),
                     dict(forecast=replace(self.f, horizon=1)),
                     dict(forecast=replace(self.f, settings={"options": {}})),
                     dict(benchmark={"A": 2., "B": -1.}), dict(portfolios={"empty": {}}),
                     dict(portfolios={"missing": {"Q": .1}}), dict(residual=float("nan"))]:
            with self.assertRaises(ValueError):
                self.run_model(**args)

    def history(self, n):
        rng = np.random.default_rng(276)
        rows, forecasts = [], []
        for i in range(n):
            day = str(date(2010, 1, 1) + timedelta(days=i)) + "T21:00:00Z"
            outcomes = {name: (v, day) for name, v in zip(self.f.securities,
                        rng.normal(0, .007) + .006*rng.standard_t(5, 4))}
            rows.append(Session(day, self.f.securities, None, outcomes, {}))
            forecasts.extend([replace(self.f, close=day, horizon=1,
                                      factor_covariance=self.f.factor_covariance/21,
                                      specific_variance=self.f.specific_variance/21),
                              replace(self.f, close=day)])
        return rows, forecasts

    def test_joint_forecast_preserves_fitted_marginals_and_uses_path_ranks(self):
        rows, forecasts = self.history(1050)
        books = {name: self.books[name] for name in ("market", "hedge")}
        expected = portfolio_risk(forecasts, rows, books)
        adj = Adjustment(rows[-1].close, market=1.6, tilt=.08, stocks={"A": (.4, 3.)})
        joint = joint_portfolio_risk(iter(forecasts), iter(rows), books, self.index,
                                     self.library, adjustment=adj)
        self.assertEqual(joint.close, rows[-1].close)
        for name in books:
            law = joint.loss(name)
            self.assertTrue(law.mass)
            self.assertEqual(law, expected[name][21][-1])
        a, b = joint.loss("market"), joint.loss("hedge")
        for confidence in (.90, .95, .975, .99):
            x, y = a.tail(confidence)[0], b.tail(confidence)[0]
            both = joint.joint_probability("market", x, "hedge", y)
            self.assertAlmostEqual(both, joint.joint_breach_probability("market", "hedge", confidence))
            self.assertGreater(both, 0.)
            self.assertLessEqual(both, 1-confidence)
        for x in (-.1, 0., .02, .4):
            p, q = a.probability(x), b.probability(.01)
            both = joint.joint_probability("market", x, "hedge", .01)
            self.assertAlmostEqual(both, joint.joint_probability("hedge", .01, "market", x))
            self.assertGreaterEqual(both+1e-14, max(0., p+q-1))
            self.assertLessEqual(both, min(p, q))
            self.assertAlmostEqual(joint.joint_probability("market", x, "market", .01),
                                   a.probability(max(.01, x)))

    def test_joint_warmup_complements_and_invalid_inputs(self):
        rows, forecasts = self.history(15)
        books = {name: self.books[name] for name in ("long", "short")}
        joint = joint_portfolio_risk(forecasts, rows, books, self.index, self.library)
        self.assertFalse(joint.loss("long").fitted)
        self.assertAlmostEqual(joint.joint_breach_probability("long", "short"), 0.)
        self.assertAlmostEqual(joint.joint_probability("long", -.03, "short", -.05),
                               joint.loss("long").probability(-.03) - joint.loss("long").probability(.05))
        with self.assertRaises(ValueError):
            joint.joint_breach_probability("short", "long", 1.)
        with self.assertRaises(ValueError):
            joint.joint_probability("short", np.nan, "long", 0.)
        with self.assertRaises(ValueError):
            joint_portfolio_risk(forecasts, rows, {"bad": {"missing": 1.}}, self.index, self.library)
        with self.assertRaises(ValueError):
            joint_portfolio_risk(forecasts[:-1], rows, books, self.index, self.library)
        with self.assertRaises(ValueError):
            joint_portfolio_risk(forecasts, rows, books, self.index, self.library,
                                 adjustment=Adjustment(rows[-2].close))
