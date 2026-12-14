from dataclasses import replace
from datetime import date, timedelta
import unittest

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.risk.forecast import Forecast, Session
    from stated.risk.joint import Scenarios, _calibrate, joint_forecasts


@unittest.skipIf(np is None, "install the risk extra")
class JointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = ("C", "A", "B")
        x = np.ones((3, 1))
        peer = ((np.array([0, 2]), np.array([[1., .4], [.4, 1.]])),)
        rng = np.random.default_rng(42)
        cls.sessions, cls.forecasts = [], []
        cls.groups = {"A": 1, "B": 1, "C": 2}
        for i in range(1003):
            stamp = (date(2010, 1, 1) + timedelta(days=i)).isoformat() + "T21:00:00Z"
            r = .01 * rng.normal(size=3) - .05 * ((rng.random() < .04) - .04)
            rows = {s: (v, stamp) for s, v in zip(names, r)}
            if i == 1:
                rows["C"] = (10., "2024-01-01T00:00:00Z")
            cls.sessions.append(Session(stamp, names, x, rows, {}))
            for h in (1, 21):
                cls.forecasts.append(Forecast(stamp, h, names, ("m",), ("market",), x,
                                              np.array([[.0001*h]]), np.full(3, .0001*h), {}, {}, peer))
        cls.path = list(joint_forecasts(cls.forecasts, cls.sessions, cls.groups))

    def test_prior_close_alignment_peer_subset_and_maturity(self):
        self.assertTrue(all(f is None for f in self.path[:1001]))
        f = self.path[1001]
        self.assertTrue(np.isnan(f.shocks[0]).all())
        self.assertTrue(np.isnan(f.long[:21]).all())
        for h in (1, 21):
            b = f.loadings[h]
            ix = [1, 2, 0]
            np.testing.assert_allclose(b @ b.T, self.forecasts[-1 if h == 21 else -2].covariance()[np.ix_(ix, ix)])
            realized = [sum(s.returns[k][0] for s in self.sessions[1002-h:1002]) for k in f.securities]
            np.testing.assert_allclose(b @ (f.shocks if h == 1 else f.long)[-1], realized)
        wrong = replace(self.sessions[0], diagnostics={"convention": "other"})
        with self.assertRaises(ValueError):
            next(joint_forecasts(self.forecasts, [wrong], self.groups))

    def test_downside_dependence_and_covariance_budget(self):
        f = self.path[-1]
        a = f.simulate(seed=7)
        np.testing.assert_array_equal(a.returns, f.simulate(seed=7).returns)
        self.assertGreater(np.mean((a.returns < -.025).all(1)), .01)
        self.assertLess(np.mean((a.returns > .025).all(1)), .005)
        _, _, scale = _calibrate(f.shocks, f.long, f.block)
        for h, event in [(1, (.02, {"A": -.06, "C": .01})), (21, None)]:
            sample = f.simulate(h, draws=60000, event=event)
            b = f.loadings[h] * scale[h]
            np.testing.assert_allclose(np.cov(sample.returns.T), b @ b.T, atol=.00001*h, rtol=.05)
            q, es, parts = sample.tail({"A": 1., "B": -.5})
            self.assertGreater(es, q)
            self.assertAlmostEqual(sum(parts.values()), es)
        with self.assertRaisesRegex(ValueError, "exhausts"):
            f.simulate(event=(.5, {"A": -1.}))

    def test_split_tied_mass_symmetrically(self):
        s = Scenarios(("A", "B"), -np.array([[4, 0], [0, 4], [7, 0], [0, 0], [1, 1], [0, 0]]))
        book = {"A": 1., "B": 1.}
        q, es, parts = s.tail(book, .75)
        self.assertEqual(q, 4.)
        self.assertAlmostEqual(es, 6., places=13)
        self.assertAlmostEqual(parts["B"], 2/3)
        self.assertEqual(s.probability(book, 4.), 1/6)
        with self.assertRaises(ValueError):
            s.tail(book)
        with self.assertRaises(ValueError):
            s.loss({"unknown": 1.})
