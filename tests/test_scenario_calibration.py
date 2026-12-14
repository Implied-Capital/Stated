from dataclasses import replace
from datetime import date, timedelta
import unittest

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.risk.calibration import _fit, fit_calibration, portfolio_calibration
    from stated.risk.forecast import Forecast, Session


@unittest.skipIf(np is None, "install the risk extra")
class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(112)
        self.r = .01 * self.rng.normal(size=(700, 2))
        self.c = np.broadcast_to(np.array([1., 18.])[:, None, None] * np.eye(2) * .0001,
                                 (700, 2, 2, 2)).copy()
        self.w = np.array([[.5, .5], [1., 0.], [.5, -.5]])

    def test_pooled_solution_and_sensitivity(self):
        x = self.rng.normal(size=(3, 630, 2))
        x[:, :, 0] = 1.
        y = self.rng.standard_t(6, size=x.shape[:2]) * np.exp(-.2 * x[:, :, 1])
        current = x[:, -1]
        beta, sensitivity = _fit(x, y, 1, current)
        # Check the joint score and the influence of each 63-day block
        # against the full six-dimensional penalized Hessian.
        ratio = y*y / (y*y + 4*np.exp(2*np.einsum("ktp,kp->kt", x, beta)))
        score = x * (7*ratio-1)[:, :, None]
        penalty = np.kron(np.eye(3), np.diag([25., 256.]))
        penalty -= np.kron(np.ones((3, 3))/3, np.diag([25**2/34, 256**2/320]))
        np.testing.assert_allclose(score.sum(axis=1).ravel(), penalty @ beta.ravel(), atol=.002)
        h = penalty.copy()
        for j in range(3):
            ix = slice(2*j, 2*j+2)
            h[ix, ix] += x[j].T @ (x[j] * (14 * ratio[j] * (1-ratio[j]))[:, None])
        blocks = score.reshape(3, 10, 63, 2).sum(2)
        blocks -= blocks.mean(1, keepdims=True)
        rhs = blocks.transpose(0, 2, 1).reshape(6, 10)
        impact = np.linalg.solve(h, rhs).reshape(3, 2, 10)
        np.testing.assert_allclose(sensitivity, np.linalg.norm((impact*current[:, :, None]).sum(1), axis=1))

    def test_dated_history_matches_arrays_and_rejects_late_legs(self):
        rows, forecasts = [], []
        names = ("B", "A")
        books = [dict(zip(names, w)) for w in self.w]
        for i, r in enumerate(self.r):
            stamp = (date(2010, 1, 1) + timedelta(days=i)).isoformat() + "T20:00:00Z"
            rows.append(Session(stamp, names, np.ones((2, 1)), dict(zip(names, [(v, stamp) for v in r])), {}))
            for j, h in enumerate((1, 21)):
                forecasts.append(Forecast(stamp, h, names[::-1], ("m",), ("market",),
                                          np.ones((2, 1)), np.zeros((1, 1)), self.c[i, j].diagonal(), {}, {}))
        ref = fit_calibration(self.r, self.c, self.w, 21)
        fitted = portfolio_calibration(forecasts, rows, names, books, 21)
        np.testing.assert_allclose(fitted.errors, ref.errors)
        self.assertEqual(len(fitted.errors), 700-126-21)
        # Today's forecast has no matured label, so only its prediction can change.
        self.c[-1, 1] *= 4
        changed = fit_calibration(self.r, self.c, self.w, 21)
        np.testing.assert_allclose(changed.errors, ref.errors)
        with self.assertRaisesRegex(ValueError, "aligned"):
            portfolio_calibration(forecasts[1:], rows, names, books, 21)
        rows[-2].returns["A"] = (.99, rows[-1].close)
        with self.assertRaisesRegex(ValueError, "warmup"):
            portfolio_calibration(forecasts, rows, names, books, 21)

    def test_coherence_hedges_ties_and_sensitivity_shrinkage(self):
        fitted = fit_calibration(self.r, self.c, self.w)
        a = self.rng.integers(-4, 5, size=1000) * .01
        draws = np.column_stack((a, 2*a))
        adjusted = fitted.apply(draws)
        np.testing.assert_allclose(adjusted.mean(axis=0), 0., atol=1e-14)
        np.testing.assert_allclose(adjusted[:, 1], 2*adjusted[:, 0], atol=1e-14)
        np.testing.assert_allclose(fitted.apply(draws[::-1])[::-1], adjusted, atol=1e-14)
        weak = replace(fitted, sensitivity=np.full(3, 100.)).apply(draws)
        self.assertLess(np.linalg.norm(weak-draws), np.linalg.norm(adjusted-draws))
        with self.assertRaisesRegex(ValueError, "varying"):
            fitted.apply(np.ones_like(draws))
        with self.assertRaisesRegex(ValueError, "finite"):
            fit_calibration(self.r * np.nan, self.c, self.w)
        with self.assertRaisesRegex(ValueError, "positive"):
            fit_calibration(self.r, self.c, self.w * 0)

    def test_learns_asymmetric_volatility_from_signed_market(self):
        r = self.rng.normal(size=(2000, 2)) * .01
        r[1:, 1] *= np.where(r[:-1, 0] < 0, 1.8, .6)
        c = np.broadcast_to(self.c[0], (len(r), 2, 2, 2))
        r[-1, 0] = -.02
        down = fit_calibration(r, c, np.eye(2))
        r[-1, 0] = .02
        up = fit_calibration(r, c, np.eye(2))
        self.assertGreater(down.scale[1], 1.4 * up.scale[1])
