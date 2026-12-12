import math
import unittest
import warnings

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.risk import shrinkage, stats


@unittest.skipIf(np is None, "install the risk extra")
class RiskStatisticsTests(unittest.TestCase):
    def test_shrinkage_preserves_trace_and_changes_with_variance_units(self):
        for shape in ((64, 15), (15, 64), (12, 1), (13, 12)):
            with self.subTest(shape=shape):
                observations = np.random.default_rng(17).normal(size=shape)
                result = shrinkage.qis(observations)
                self.assertEqual(result.shape, (shape[1], shape[1]))
                self.assertTrue(np.isfinite(result).all())
                self.assertGreaterEqual(np.linalg.eigvalsh(result).min(), -1e-12)
                self.assertAlmostEqual(np.trace(result), observations.var(axis=0, ddof=1).sum())
                np.testing.assert_allclose(result, result.T, atol=1e-12)
                np.testing.assert_allclose(shrinkage.qis(observations * 0.01), result / 10000, atol=1e-12)

    def test_zero_information_and_invalid_inputs_are_refused(self):
        for observations in ([], [[1, 2]], [[1], [np.nan]], [[0], [0]], [[3], [3]], [[], []]):
            with self.subTest(observations=observations), self.assertRaises(ValueError):
                shrinkage.qis(observations)
        for sample, count in ((np.eye(2), 0), (np.diag([-1, 1]), 2), (np.ones((2, 3)), 3)):
            with self.assertRaises(ValueError):
                shrinkage.qis_from_sample(sample, count)
        np.testing.assert_allclose(shrinkage.qis([[2]], demean=False), [[4]])

    def test_loss_and_calibration_exclude_failed_forecasts(self):
        variance = np.array([[4, 1], [0, -1], [np.inf, np.nan], [1, 4]], dtype=float)
        returns = np.array([[2, 1], [2, 1], [1, 2], [np.nan, -2]])
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            report = stats.family_summary(variance, returns, min_obs=2)
        self.assertEqual((report["days"], report["scored"], report["excluded"]), (2, 3, 5))
        self.assertEqual(report["portfolios"], 1)
        self.assertEqual(report["calibration_pooled"], 1)
        self.assertEqual(report["calibration_median"], 1)
        self.assertAlmostEqual(report["loss"], 1 + 0.75 * math.log(4))
        with self.assertRaises(ValueError):
            stats.qlike(variance, returns[:, :1])

    def test_paired_loss_uses_common_cells_then_weights_days_equally(self):
        first = np.array([[2, 5], [4, np.nan], [3, np.nan]])
        second = np.array([[1, 2], [1, 20], [np.nan, 30]])
        report = stats.diebold_mariano(first, second)
        self.assertEqual((report["paired"], report["days"]), (3, 2))
        self.assertEqual(report["mean_diff"], 2.5)
        self.assertTrue(np.isnan(report["se"]))
        with self.assertRaises(ValueError):
            stats.diebold_mariano(first, second[:1])
        sequence = np.arange(20, dtype=float)
        independent = sequence.std() / math.sqrt(len(sequence))
        self.assertAlmostEqual(stats.newey_west_se(sequence, 0), independent)
        self.assertGreater(stats.newey_west_se(sequence, 1), independent)
        self.assertTrue(np.isnan(stats.newey_west_se(sequence, 20)))
        with self.assertRaises(ValueError):
            stats.newey_west_se(sequence, -1)

    def test_no_overlap_reports_no_estimate(self):
        left = np.full((12, 2), np.nan)
        left[:6, 0] = np.arange(6)
        left[6:, 1] = np.arange(6)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            report = stats.family_summary(left, np.full_like(left, np.nan))
            comparison = stats.diebold_mariano(left, left[:, ::-1])
            residuals = stats.leftover_correlation(left, min_obs=6)
        self.assertEqual((comparison["days"], comparison["paired"], report["scored"]), (0, 0, 0))
        self.assertTrue(np.isnan(comparison["mean_diff"]))
        self.assertTrue(np.isnan(report["loss"]))
        self.assertTrue(np.isnan(residuals["mean_abs_corr"]))
