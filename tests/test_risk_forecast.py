from dataclasses import replace
from datetime import date, timedelta
import json
import unittest

try:
    import numpy as np
except ImportError:
    np = None
else:
    from risk_simulation import simulate
    from stated.risk.forecast import Config, Session, walk_forward


@unittest.skipIf(np is None, "install the risk extra")
class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.factors = ("market", "industry_1", "industry_2", "size")
        self.blocks = ("market", "industry", "industry", "style")
        x, _, _, returns = simulate(T=80, N=20, K=4, seed=28)
        names = tuple(f"S{i}" for i in range(len(x)))
        self.sessions = []
        for i, row in enumerate(returns):
            day = date(2025, 1, 1) + timedelta(days=i)
            close = day.isoformat() + "T21:00:00Z"
            self.sessions.append(Session(close, names, x, dict(zip(names, [(r, close) for r in row])), {}))

    def forecasts(self, sessions, **options):
        return list(walk_forward(sessions, factors=self.factors, blocks=self.blocks, **options))

    def test_horizons_are_reconstructible_and_future_inputs_cannot_affect_them(self):
        forecasts = self.forecasts(self.sessions)
        self.assertEqual(len(forecasts), 160)
        for forecast in forecasts:
            record = json.loads(json.dumps(forecast.export(), allow_nan=False))
            x = np.asarray(record["exposures"])
            covariance = x @ record["factor_covariance"] @ x.T + np.diag(record["specific_variance"])
            np.testing.assert_allclose(covariance, forecast.covariance())
            np.testing.assert_allclose(covariance, covariance.T, atol=1e-12)
            self.assertTrue(np.linalg.eigvalsh(covariance).min() >= -1e-12)
            self.assertEqual(record["securities"], list(self.sessions[0].securities))
        self.assertEqual([f.horizon for f in forecasts[:2]], [1, 21])
        self.assertEqual(forecasts[-1].diagnostics["updates"], 79)
        self.assertFalse(np.allclose(forecasts[-1].covariance(), forecasts[-2].covariance() * 21))
        prefix = self.forecasts(self.sessions[:12])
        self.assertEqual([f.export() for f in prefix], [f.export() for f in forecasts[:24]])

    def test_learn_on_prior_exposures_with_exits_duplicates_and_delayed_observations(self):
        first, second, third = self.sessions[:3]
        update = replace(second, exposures=second.exposures * 2)
        initial = self.forecasts([first, second])[-2]
        changed = self.forecasts([first, update])[-2]
        np.testing.assert_array_equal(changed.factor_covariance, initial.factor_covariance)
        np.testing.assert_array_equal(changed.specific_variance, initial.specific_variance)
        self.assertFalse(np.allclose(changed.covariance(), initial.covariance()))
        sparse = replace(second, securities=("new", "S2"), exposures=np.ones((2, 4)),
                         returns={"S0": (0.01, second.close), "S1": (0.05, second.close[:10]),
                                  "S2": (0.01, second.close[:10] + "T21:00:01Z")})
        last = replace(third, securities=("new",), exposures=np.ones((1, 4)), returns={})
        rows = self.forecasts([first, sparse, last])
        self.assertEqual(rows[2].diagnostics["returns_used"], 1)
        self.assertEqual(rows[2].diagnostics["missing_or_late"], 19)
        self.assertEqual(rows[2].diagnostics["without_history"], 2)
        self.assertEqual(rows[-1].diagnostics["updates"], 1)
        self.assertEqual(rows[-1].covariance().shape, (1, 1))
        self.assertGreater(rows[-1].specific_variance[0], 0)

    def test_invalid_inputs(self):
        first, second = self.sessions[:2]
        for changes, message in [
                ({"close": first.close}, "increasing"),
                ({"securities": ("A", "A")}, "distinct ID"),
                ({"exposures": np.full((20, 4), np.nan)}, "finite exposures"),
                ({"returns": {"S1": (np.inf, second.close)}}, "invalid return"),
                ({"returns": {"S1": (0, first.close)}}, "predates")]:
            with self.assertRaisesRegex(ValueError, message):
                self.forecasts([first, replace(second, **changes)])
        with self.assertRaisesRegex(ValueError, "corr_shrink"):
            self.forecasts([first], config=Config(corr_shrink=1.1))
