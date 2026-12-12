from dataclasses import asdict, replace
import json
import unittest

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.factor_fit import Sample, fit


@unittest.skipIf(np is None, "install the factors extra")
class FitTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(48)
        self.sector = np.arange(60) % 2
        self.style = rng.standard_normal(60)
        self.candidate = self.sector * 0.3 + rng.uniform(size=60)
        y = 0.004 + 0.01 * self.sector + 0.003 * self.style - 0.009 * self.candidate
        self.rows = [Sample(str(i), x, y[i], (self.sector[i], self.style[i]), i + 1)
                     for i, x in enumerate(self.candidate)]

    def test_known_return_and_weighted_variance(self):
        fitted = fit(self.rows, controls=2)
        self.assertIsNone(fitted.failure)
        self.assertAlmostEqual(fitted.factor_return, -0.009)
        self.assertAlmostEqual(fitted.augmented_error, 0)
        self.assertGreater(fitted.incremental_r2, 0)
        self.assertGreater(fitted.overlap_r2, 0)
        self.assertEqual(len(fitted.correlations), 2)
        np.testing.assert_allclose(fitted.augmented_coefficients, (0.004, 0.01, 0.003, -0.009))
        json.dumps(asdict(fitted), allow_nan=False)
        weights = np.arange(1, 61)
        mean = np.average(self.candidate, weights=weights)
        spread = np.sqrt(np.average((self.candidate - mean) ** 2, weights=weights))
        normalized = fit(self.rows, controls=2, normalize=True)
        self.assertAlmostEqual(normalized.factor_return, -0.009 * spread)
        self.assertAlmostEqual(normalized.incremental_r2, fitted.incremental_r2)
        self.assertAlmostEqual(normalized.center, mean)
        self.assertAlmostEqual(normalized.scale, spread)

    def test_same_complete_rows_and_weights_in_both_models(self):
        valid = self.rows[:40]
        extra = [Sample("missing", None, 1000, (1, 2)), Sample("zero_weight", 1, 1000, (0, 2), 0),
                 Sample("control", 1, 1000, (1, None)), Sample("outcome", 0, float("nan"), (1, 2))]
        paired = fit(valid + extra, controls=2)
        self.assertEqual((paired.eligible, paired.covered, paired.used), (44, 43, 40))
        self.assertEqual(paired.missing, {"control_1": 1, "exposure": 1, "weight": 1, "return": 1})
        self.assertEqual(paired.baseline_error, fit(valid, controls=2).baseline_error)
        self.assertEqual(paired.augmented_error, fit(valid, controls=2).augmented_error)
        with self.assertRaisesRegex(ValueError, "security"):
            fit(valid + valid, controls=2)
        with self.assertRaisesRegex(ValueError, "controls"):
            fit(valid, controls=0)

    def test_failed_days_never_supply_a_zero_estimate(self):
        for rows, reason in (
            (self.rows[:4], "insufficient_observations"),
            ([replace(r, exposure=0) for r in self.rows], "zero_exposure"),
            ([replace(r, exposure=1) for r in self.rows], "constant_exposure"),
            ([replace(r, exposure=r.controls[0]) for r in self.rows], "rank_deficient"),
            ([replace(r, exposure=r.controls[0] + 1e-10 * r.exposure) for r in self.rows], "unstable"),
            ([replace(r, controls=(None, 1)) for r in self.rows], "missing_baseline"),
            ([replace(r, controls=(r.controls[0],) * 2) for r in self.rows], "rank_deficient_baseline"),
            ([replace(r, outcome=0.02) for r in self.rows], "constant_returns"),
        ):
            with self.subTest(reason):
                result = fit(rows, controls=2)
                self.assertEqual(result.failure, reason)
                self.assertIsNone(result.factor_return)
                self.assertIsNone(result.incremental_r2)
                if reason == "rank_deficient":
                    self.assertAlmostEqual(result.overlap_r2, 1)
                json.dumps(asdict(result), allow_nan=False)

    def test_residual_returns_and_change_of_units(self):
        rows = [Sample(r.security_id, r.exposure, r.exposure * 0.002) for r in self.rows]
        result = fit(rows, controls=0)
        self.assertEqual(result.correlations, ())
        self.assertAlmostEqual(result.incremental_r2, 1)
        self.assertAlmostEqual(result.factor_return, 0.002)
        scaled = fit([replace(r, exposure=r.exposure * 100) for r in rows], controls=0)
        self.assertAlmostEqual(scaled.factor_return, result.factor_return / 100)
