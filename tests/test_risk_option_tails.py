from dataclasses import replace
import math
import unittest

try:
    import numpy as np
    from scipy.integrate import quad
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast
    from stated.risk.option_tails import History, Strip, _both, option_risk


@unittest.skipIf(np is None, "install the risk extra")
class OptionTailTests(unittest.TestCase):
    def setUp(self):
        self.day = Forecast("2021-01-04T21:00:00Z", 1, ("A", "B"), ("M",), ("market",),
                            np.ones((2, 1)), np.array([[.0002]]), np.full(2, .0001), {}, {},
                            ((np.arange(2), np.array([[1., .3], [.3, 1.]])),))
        self.month = replace(self.day, horizon=21, factor_covariance=self.day.factor_covariance*21,
                             specific_variance=self.day.specific_variance*21)
        self.front = Strip("2021-01-04T10:30:00-05:00", 6, .002, .0017, .3)
        self.back = replace(self.front, sessions=21, variance=.008, atm=.006)
        self.market = {"A": .5, "B": .5}
        x = np.linspace(-2., 3., 3000)
        self.history = History(self.day.close, x, 1 + x*x, 1.2)

    def model(self, **changes):
        args = dict(daily=self.day, monthly=self.month, horizon=21, benchmark=self.market,
                    front=self.front, back=self.back)
        return option_risk(**(args | changes))

    def test_marginal_and_pooled_expected_shortfall(self):
        for model in (self.model(horizon=1, back=None), self.model(),
                      self.model(stocks={"A": self.front}, history=self.history)):
            for weights in (self.market, {"A": 1}, {"A": -.5, "B": .5}):
                f = model.loss(weights)
                self.assertAlmostEqual(f.mean @ f.mass, 0.)
                for c in (.95, .99):
                    q, es = f.tail(c)
                    self.assertAlmostEqual(f.probability(q), 1-c)
                    self.assertAlmostEqual(es, q + quad(f.probability, q, np.inf)[0]/(1-c))
                    self.assertGreater(es, q)

    def test_peer_hedge_and_stress(self):
        model = self.model()
        spread = model.loss({"A": 1, "B": -1})
        self.assertAlmostEqual(spread.mass @ spread.scale**2, 2*.0001*21*(1-.3))
        f = model.loss(self.market)
        self.assertGreater(f.probability(.2), 1-f.probability(-.2))
        negative = self.model(back=replace(self.back, skew=-self.back.skew))
        self.assertAlmostEqual(negative.loss(self.market).probability(.2), 1-f.probability(-.2))
        quoted = self.model(stocks={"A": replace(self.front, variance=.02)})
        self.assertGreater(quoted.loss({"A": 1}).tail(.99)[0], model.loss({"A": 1}).tail(.99)[0])
        self.assertEqual(quoted.loss({"B": 1}).tail(.99), model.loss({"B": 1}).tail(.99))

    def test_joint_limits_symmetry_and_quadrants(self):
        for rho in (-.98, -.2, 0., .7, .9999):
            self.assertAlmostEqual(_both(0., 0., rho), .25 + math.asin(rho)/(2*math.pi))
        model = self.model(history=self.history)
        a, b = {"A": 1}, {"B": 1}
        p = model.loss(a).probability(.1)
        self.assertAlmostEqual(model.joint_probability(a, .1, a, .04), p)
        self.assertAlmostEqual(model.joint_probability(a, .1, {"A": -1}, .1), 0.)
        both = model.joint_probability(a, .1, b, .05)
        self.assertGreater(both, p * model.loss(b).probability(.05))
        self.assertLess(both, p)
        self.assertAlmostEqual(both, model.joint_probability(b, .05, a, .1))
        self.assertAlmostEqual(p, both + model.joint_probability(a, .1, {"B": -1}, -.05))

    def test_alignment_and_availability(self):
        for stamp in ("2021-01-04", "2021-01-03T21:00:00Z", "2021-01-04T16:01:00-05:00"):
            with self.assertRaises(ValueError):
                self.model(stocks={"A": replace(self.front, observed=stamp)})
        for args in (dict(monthly=replace(self.month, securities=("B", "A"))),
                     dict(daily=replace(self.day, settings={"options": {}})),
                     dict(monthly=replace(self.month, close="2021-01-05T21:00:00Z")),
                     dict(history=replace(self.history, known="2021-01-04T21:01:00Z")),
                     dict(horizon=1, history=self.history), dict(back=None),
                     dict(back=replace(self.back, skew=np.nan)), dict(front=self.back),
                     dict(stocks={"C": self.front}), dict(benchmark={"A": 2, "B": -1})):
            with self.assertRaises(ValueError):
                self.model(**args)
        for book in ({"A": 0}, {"C": 1}, {"A": True}, {"A": np.inf}):
            with self.assertRaises(ValueError):
                self.model().loss(book)
