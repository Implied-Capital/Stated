from dataclasses import replace
import unittest

try:
    import numpy as np
    from scipy.integrate import quad
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast
    from stated.risk.option_filter import Adjustment
    from stated.risk.path_risk import path_risk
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
