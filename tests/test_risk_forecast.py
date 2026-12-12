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

    def test_attribution_reconciles_with_prior_variance_and_missing_returns(self):
        from stated.risk.attribution import BLOCKS, explain
        one, month = self.forecasts(self.sessions)[-2:]
        returns = {name: value for name, value in zip(one.securities, np.linspace(-0.03, 0.04, 20))}
        returns["S1"] = None
        before = one.export()
        rows = explain(one, returns)
        self.assertNotIn("S1", rows)
        self.assertEqual(len(rows), 19)
        for i, name in enumerate(one.securities):
            if name not in rows:
                continue
            row = rows[name]
            self.assertEqual(set(row["contributions"]), {*BLOCKS, "own"})
            self.assertAlmostEqual(sum(row["contributions"].values()), returns[name], places=13)
            self.assertAlmostEqual(sum(row["variances"].values()) + sum(row["cross_terms"].values()),
                                   one.covariance()[i, i], places=13)
            self.assertEqual(row["contributions"]["peers"], 0)
            self.assertEqual(row["variances"]["unnamed"], 0)
        self.assertEqual(one.export(), before)
        with self.assertRaisesRegex(ValueError, "one-session"):
            explain(month, returns)
        with self.assertRaisesRegex(ValueError, "outside"):
            explain(one, {"absent": 0})
        with self.assertRaisesRegex(ValueError, "finite"):
            explain(one, {"S1": np.nan})
        with self.assertRaisesRegex(ValueError, "no matching"):
            explain(one, {})

    def test_shared_and_specific_returns_are_distinct(self):
        from stated.risk.attribution import explain
        prior = self.forecasts(self.sessions)[-2]
        prior = replace(prior, blocks=("market", "unnamed", "peers", "style"))
        observed = np.linspace(0, 0.02, len(prior.securities))
        rows = explain(prior, dict(zip(prior.securities, observed)))
        coefficients = prior.factor_covariance @ prior.exposures.T @ np.linalg.solve(prior.covariance(), observed)
        np.testing.assert_allclose([r["contributions"]["unnamed"] for r in rows.values()],
                                   prior.exposures[:, 1] * coefficients[1])
        np.testing.assert_allclose([r["contributions"]["own"] for r in rows.values()],
                                   observed - prior.exposures @ coefficients)
        self.assertGreater(rows["S2"]["variances"]["peers"], 0)
        self.assertNotEqual(rows["S2"]["cross_terms"]["market/peers"], 0)

    def test_held_out_comparison_pairs_security_ids_and_fixed_portfolios_at_both_horizons(self):
        from stated.risk.scoring import Evaluation, compare
        forecasts = self.forecasts(self.sessions)
        alternative = [replace(f, securities=f.securities[::-1], exposures=f.exposures[::-1],
                               specific_variance=f.specific_variance[::-1]) for f in forecasts]
        rules = Evaluation(self.sessions[10].close[:10], self.sessions[-1].close[:10], min_obs=10)
        books = {"pair": {"S0": 0.5, "S2": -0.5}}
        result = compare(forecasts, alternative, self.sessions, rules, portfolios=books)
        json.dumps(result, allow_nan=False)
        for horizon, days in (("1", 69), ("21", 49)):
            for family, size in (("securities", 20), ("portfolios", 1)):
                score = result[horizon][family]
                paired = score["candidate_minus_baseline"]
                self.assertEqual(paired["paired"], days * size)
                self.assertAlmostEqual(paired["mean_diff"], 0)
                self.assertEqual(score["baseline"]["scored"], score["candidate"]["scored"])
                self.assertIsNotNone(score["candidate"]["calibration_pooled"])
        self.assertEqual(result["21"]["portfolios"]["lags"], 20)
        short = replace(rules, last_outcome=self.sessions[14].close[:10])
        sample = compare(forecasts, alternative, self.sessions, short)
        self.assertIn("unrun", sample["21"])
        self.assertIsNone(sample["1"]["securities"]["candidate_minus_baseline"]["se"])

    def test_missing_prices_or_one_forecast_remove_both_scores(self):
        from stated.risk.scoring import Evaluation, compare
        forecasts = self.forecasts(self.sessions)
        sessions = self.sessions[:5]
        rules = Evaluation(sessions[0].close[:10], sessions[-1].close[:10])
        sessions[-1] = replace(sessions[-1], returns={})
        result = compare(forecasts, forecasts[2:], sessions, rules)["1"]["securities"]
        self.assertEqual(result["missing_forecasts"], 1)
        self.assertEqual(result["baseline"]["scored"], 40)
        self.assertEqual(result["candidate"]["scored"], 40)
        with self.assertRaisesRegex(ValueError, "one forecast"):
            compare(forecasts, forecasts * 2, sessions, rules)

    def test_paired_scores_require_consistent_units_and_use_the_full_covariance(self):
        from stated.risk.scoring import Evaluation, compare
        forecasts = self.forecasts(self.sessions[:2])
        a = forecasts[0]
        w = np.array([1., -1.] + [0.] * 18)
        variance = w @ a.covariance() @ w
        realized = sum(w[i] * self.sessions[1].returns[s][0] for i, s in enumerate(a.securities))
        rules = Evaluation(a.close[:10], self.sessions[1].close[:10])
        scores = compare([a], [a], self.sessions, rules, portfolios={"pair": {"S0": 1, "S1": -1}})
        self.assertAlmostEqual(scores["1"]["portfolios"]["baseline"]["loss"],
                               np.log(variance) + realized ** 2 / variance)
        with self.assertRaisesRegex(ValueError, "convention"):
            compare([a], [replace(a, diagnostics={"convention": "excess"})], self.sessions, rules)

    def test_paired_files_keep_outcomes_separate_from_prior_forecasts(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from stated.risk.panel import Panel
        from stated.risk.reports import save
        from stated.risk.scoring import Evaluation
        from stated.ui.risk import reports
        first = Panel(self.factors, self.blocks, tuple(self.sessions[:4]))
        rules = Evaluation("2025-01-01", "2025-01-04")
        with TemporaryDirectory() as directory:
            db = Path(directory) / "research.sqlite"
            db.touch()
            options = dict(label="Synthetic", inputs={"seed": 28})
            folder = save(db, first, first, rules, **options)
            self.assertEqual(reports(db)[0]["id"], folder.name)
            self.assertEqual(json.loads((folder / "plan.json").read_bytes())["inputs"], {"seed": 28})
            daily = reports(db, folder.name, rules.first_close, "1")
            self.assertEqual(daily["candidate"], json.loads(json.dumps(next(first.forecasts()).export())))
            self.assertEqual(daily["moves"]["outcome"], self.sessions[1].close)
            self.assertAlmostEqual(daily["moves"]["attribution"]["S2"]["return"],
                                   self.sessions[1].returns["S2"][0])
            self.assertNotIn("moves", reports(db, folder.name, rules.last_outcome, "1"))
            self.assertNotIn("moves", reports(db, folder.name, rules.first_close, "21"))
            changed = replace(first, sessions=(*first.sessions[:-1], replace(first.sessions[-1], returns={})))
            with self.assertRaisesRegex(ValueError, "identical outcomes"):
                save(db, first, changed, rules, **options)
            self.assertEqual(list(folder.parent.iterdir()), [folder])
            self.assertEqual(db.read_bytes(), b"")

    def test_residual_component_is_trailing_and_distinct_from_own_risk(self):
        from stated.risk.attribution import explain
        from stated.risk.panel import Panel
        from stated.risk.residuals import unnamed
        direction = np.array([1., -1.] * 10)
        sessions = []
        for i, row in enumerate(self.sessions[:12]):
            moves = direction * (.01 if i % 2 else -.01)
            sessions.append(replace(row, exposures=np.ones((20, 1)),
                                    returns={s: (r, row.close) for s, r in zip(row.securities, moves)}))
        panel = Panel(("market",), ("market",), tuple(sessions))
        extended = unnamed(panel, window=5)
        self.assertFalse(extended.sessions[4].exposures[:, 1].any())
        for row in extended.sessions[5:]:
            self.assertAlmostEqual(abs(row.exposures[:, 1] @ direction), 20.)
        prior = list(extended.forecasts())
        one = list(unnamed(replace(panel, sessions=tuple(sessions[:7])), window=5).forecasts())
        self.assertEqual([f.export() for f in prior[:14]], [f.export() for f in one])
        moves = explain(prior[-4], {s: r for s, (r, _) in sessions[-1].returns.items()})["S0"]
        self.assertGreater(moves["variances"]["unnamed"], 0)
        self.assertGreater(moves["variances"]["own"], 0)
        self.assertAlmostEqual(sum(moves["contributions"].values()), moves["return"])
        sessions[-1].returns.pop("S0")
        sparse = unnamed(panel, window=5).sessions[-1]
        self.assertEqual(sparse.exposures[0, 1], 0)
        self.assertEqual(sparse.diagnostics["residual_eligible"], 19)
        with self.assertRaisesRegex(ValueError, "three"):
            unnamed(panel, window=2)
