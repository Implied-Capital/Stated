import csv
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.exposures import ExposureSpec

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.factors import Experiment, estimate
    from stated.factor_validation import validate
    from stated.factor_reports import freeze, run


@unittest.skipIf(np is None, "install the factors extra")
class PanelTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "trial.sqlite"
        self.db = self.enterContext(RecordStore(self.path))
        self.days = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
        self.ids = list(range(20))
        for i in self.ids:
            self.db.create("Entity", text=f"Issuer {i}", attributes={"issuer": f"I{i}", "listing": f"S{i}"},
                           author_id="test")
        rng = np.random.default_rng(71)
        self.x = rng.uniform(size=len(self.ids))
        self.sector = [i % 2 for i in self.ids]
        self.candidate = self.series("power", self.x)
        self.control = self.series("sector", self.sector)
        self.weight = self.series("weight", [i + 1 for i in self.ids], listing=True)
        self.spec = Experiment(self.candidate, (self.control,), weight=self.weight)
        self.inputs = dict(
            membership=self.members(),
            calendar=self.source("date,close", [f"{day},{day}T21:00:00Z" for day in self.days]),
            tradability=self.source("date,security_id,tradable,available",
                [f"{day},S{i},{'false' if (day == self.days[1] and i == 0) else 'true'},{day}T10:00:00Z"
                 for day in self.days for i in self.ids]),
            returns=self.outcomes(), convention="total_simple_usd")

    def source(self, header, rows):
        return self.db.ingest_table(description=header, table_text=header + "\n" + "\n".join(rows) + "\n",
                                    attributes={"published": "2025-01-01T00:00:00Z"}, author_id="test").id

    def members(self, exits=False):
        return self.source("issuer_id,security_id,start,end,available", [
            f"I{i},S{i},{self.days[0]},{self.days[1] if exits and i > 10 else ''},2025-12-31"
            for i in self.ids])

    def series(self, key, values, listing=False):
        definition = self.db.define_feature(key=key, instructions="Example", type="number", author_id="test")
        field = "listing" if listing else "issuer"
        source = self.source(f"id,period,available,{key}",
                             [f"{'S' if listing else 'I'}{i},2025,2026-01-02T15:00:00Z,{values[i]}" for i in self.ids])
        self.db.import_feature(key, source, author_id="test", identity={field: "id"}, period="period",
                               value=key, published="available")
        return ExposureSpec(definition.id, identity=field, by="security_id" if listing else "issuer_id")

    def outcomes(self, *, residual=False, shock=0, time="21:01:00"):
        rows = []
        for day in self.days[1:]:
            for i in self.ids:
                if day == self.days[2] and i == 3 or day == self.days[3] and i > 2:
                    continue
                y = 0.013 * self.x[i]
                if not residual:
                    y += 0.001 + self.sector[i] * 0.02
                if day > self.days[1]:
                    y += shock * self.x[i]
                rows.append(f"{day},S{i},{y},total_simple_usd,{day}T{time}Z")
        return self.source("date,security_id,return,convention,available", rows)

    def test_prior_close_membership_weight_and_returns_with_failed_last_day(self):
        before = self.path.read_bytes()
        first, second, last = estimate(self.db, self.spec, **self.inputs)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual((first.decision_date, first.return_date), tuple(self.days[:2]))
        self.assertEqual((first.result.eligible, first.result.used), (20, 20))
        self.assertEqual(first.observations[0].weight.value, 1)
        self.assertEqual(second.excluded, {"not_tradable": 1})
        self.assertEqual((second.result.eligible, second.result.used), (19, 18))
        self.assertEqual(second.result.missing, {"return": 1})
        for day in first, second:
            self.assertAlmostEqual(day.result.factor_return, 0.013)
        self.assertEqual(last.result.failure, "insufficient_observations")
        self.assertIsNone(last.result.factor_return)
        changes = dict(membership=self.members(exits=True), returns=self.outcomes(shock=0.1))
        updated = estimate(self.db, self.spec, **(self.inputs | changes))
        self.assertEqual(updated[0], first)
        self.assertEqual(updated[1].result.eligible, 10)
        self.assertAlmostEqual(updated[1].result.factor_return, 0.113)

    def test_external_residual_route(self):
        residual = replace(self.spec, controls=(), residual_returns=True, weight=None)
        rows = estimate(self.db, residual, **(self.inputs | {"returns": self.outcomes(residual=True)}))
        self.assertAlmostEqual(rows[0].result.factor_return, 0.013)
        self.assertEqual(rows[0].result.correlations, ())
        for bad in (replace(self.spec, controls=()), replace(self.spec, residual_returns=True)):
            with self.assertRaisesRegex(ValueError, "baseline controls"):
                estimate(self.db, bad, **self.inputs)
        with self.assertRaisesRegex(ValueError, "predates"):
            estimate(self.db, self.spec, **(self.inputs | {"returns": self.outcomes(time="20:59:59")}))

    def test_seeded_permutations_and_two_way_split(self):
        spec = replace(self.spec, normalize=True)
        first, second, failed = estimate(self.db, spec, **self.inputs)
        report = validate(first, spec, seed=100, trials=39, sector=0)
        self.assertEqual(validate(first, spec, seed=100, trials=39, sector=0), report)
        self.assertEqual(report["reread"], {"unrun": "no_independent_reading"})
        self.assertEqual(report["permutations"]["tail_fraction"], 1 / 40)
        self.assertEqual(report["permutations"]["sectors"], 2)
        self.assertEqual(report["permutations"]["failures"], {})
        self.assertNotEqual(validate(first, spec, seed=101, trials=39, sector=0)["permutations"]["null"],
                            report["permutations"]["null"])
        forward, reverse = report["split"]
        self.assertEqual((forward["train"], forward["test"]), (reverse["test"], reverse["train"]))
        for fold in forward, reverse:
            self.assertLess(fold["augmented_error"], fold["baseline_error"])
            self.assertAlmostEqual(fold["augmented_error"], 0)
        self.assertEqual(validate(second, spec, seed=0)["permutations"]["unrun"], "no_sector_control")
        self.assertEqual(validate(failed, spec, seed=0)["unrun"], "insufficient_observations")

    def test_random_exposure_and_matched_alternative_with_missing_readings(self):
        first, second, _ = estimate(self.db, self.spec, **self.inputs)
        random = np.random.default_rng(430)
        tails = []
        for i in range(6):
            alt = replace(self.spec, candidate=self.series(f"random_{i}", random.normal(size=len(self.ids))))
            trial = estimate(self.db, alt, **self.inputs)[0]
            tails.append(validate(trial, alt, seed=78, sector=0, trials=39)["permutations"]["tail_fraction"])
        self.assertGreater(np.median(tails), 0.2)
        with self.assertRaisesRegex(ValueError, "same interval"):
            validate(first, self.spec, seed=1, reread=second)
        with self.assertRaisesRegex(ValueError, "separate definition"):
            validate(first, self.spec, seed=1, reread=first)
        reduced = replace(trial, observations=trial.observations[3:])
        matched = validate(first, self.spec, seed=1, reread=reduced)["reread"]
        self.assertEqual(matched["matched"], 17)
        self.assertAlmostEqual(matched["original"]["factor_return"], 0.013)
        self.assertLess(matched["reread"]["incremental_r2"], matched["original"]["incremental_r2"])

    def test_local_trial_folder_pins_definitions_and_retains_failures(self):
        plan = freeze(self.db, replace(self.spec, candidate=replace(self.candidate, feature="power")),
                      holdout="2026-01-06", seed=2026, trials=9, sector=0)
        self.assertEqual(plan.experiment, self.spec)
        before = self.path.read_bytes()
        with RecordStore(self.path, read_only=True) as reader:
            failed = run(reader, plan, **(self.inputs | {"convention": "unknown"}))
            report = run(reader, plan, **self.inputs)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual([path.name for path in failed.iterdir()], ["trial.json"])
        failure = json.loads((failed / "trial.json").read_text())
        self.assertEqual((failure["status"], failure["prior_trials"]), ("failed", 0))
        self.assertIn("must use", failure["error"])
        summary = json.loads((report / "trial.json").read_text())
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(summary["prior_trials"], 1)
        self.assertEqual(summary["intervals"], {"development": 1, "holdout": 2})
        self.assertEqual(summary["source_hashes"]["calendar"], self.db.source_fingerprint(self.inputs["calendar"])[0])
        self.assertEqual(summary["plan"]["experiment"]["candidate"]["feature"], self.candidate.feature)
        self.assertEqual(summary["predates_definition"], "2026-01-02" < summary["definition_written"][:10])
        metrics = json.loads((report / "diagnostics.json").read_text())
        self.assertEqual(len(metrics[0]["validation"]["permutations"]["null"]), 9)
        with (report / "returns.csv").open() as file:
            first, _, last = csv.DictReader(file)
        self.assertAlmostEqual(float(first["factor_return"]), 0.013)
        self.assertEqual((last["factor_return"], last["failure"]), ("", "insufficient_observations"))
        with (report / "exposures.csv").open() as file:
            first = next(csv.DictReader(file))
        self.assertEqual(self.db.read(first["reading_id"]).attributes["value"], float(first["exposure"]))
        self.assertEqual(first["security_id"], "S0")

    def test_all_failed_days_are_retained_with_diagnostics(self):
        plan = freeze(self.db, replace(self.spec, candidate=self.control), holdout="2026-01-06", seed=4)
        report = run(self.db, plan, **self.inputs)
        trial = json.loads((report / "trial.json").read_text())
        self.assertEqual(trial["status"], "failed")
        self.assertEqual(trial["failed_days"], 3)
        self.assertEqual(trial["error"], "no estimable days")
        self.assertEqual(len(json.loads((report / "diagnostics.json").read_text())), 3)

    def test_risk_panel_uses_dated_industry_and_style_inputs(self):
        from stated.risk.panel import panel
        options = self.inputs | {"returns": self.outcomes(time="21:00:00")}
        assignments = {"industry_a": self.control, "industry_b": self.series("other", [1-i for i in self.sector])}
        styles = {"size": self.weight}
        dataset = panel(self.db, industries=assignments, styles=styles, **options)
        self.assertEqual(dataset.blocks, ("market", "industry", "industry", "style"))
        self.assertEqual(dataset.factors, ("market", "industry:industry_a", "industry:industry_b", "style:size"))
        first, second = dataset.sessions[:2]
        self.assertEqual((len(first.securities), len(second.securities)), (20, 19))
        self.assertEqual(second.diagnostics["excluded"], {"S0": "not_tradable"})
        np.testing.assert_array_equal(first.exposures[:, 1:3].sum(axis=1), np.ones(20))
        self.assertAlmostEqual(first.exposures[:, 3].mean(), 0)
        self.assertAlmostEqual(first.exposures[:, 3].std(), 1)
        reader = first.diagnostics["readings"]["industry:industry_a"]["S1"]
        self.assertEqual(self.db.read(reader).attributes["value"], 1)
        forecasts = list(dataset.forecasts())
        self.assertEqual(forecasts[2].diagnostics["returns_used"], 20)
        self.assertEqual(forecasts[4].diagnostics["returns_used"], 18)
        self.assertEqual(len(forecasts), 8)
        # The last close still has a forecast despite having only three new returns.
        self.assertEqual(forecasts[-1].diagnostics["missing_or_late"], 17)
        inputs = options | {"returns": self.outcomes(shock=0.1, time="21:00:00"), "membership": self.members(exits=True)}
        later = panel(self.db, industries=assignments, styles=styles, **inputs)
        self.assertEqual(next(later.forecasts()).export(), forecasts[0].export())

    def test_risk_panel_reports_unknown_industries_and_excludes_late_prices(self):
        from stated.risk.panel import panel
        missing = replace(self.control, identity="no_match")
        dataset = panel(self.db, industries={"unknown": missing}, styles={"size": missing}, **self.inputs)
        forecasts = list(dataset.forecasts())
        self.assertEqual(forecasts[-1].diagnostics["updates"], 0)
        self.assertEqual(len(forecasts[0].diagnostics["unclassified"]), 20)
        self.assertEqual(forecasts[0].diagnostics["missing"]["style:size"]["S2"], "unmatched_identity")
        np.testing.assert_array_equal(forecasts[0].exposures[:, 1:], np.zeros((20, 2)))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            panel(self.db, industries={"first": self.control, "second": self.control}, styles={}, **self.inputs)
        with self.assertRaisesRegex(ValueError, "outside"):
            panel(self.db, industries={"invalid": self.weight}, styles={}, **self.inputs)

    def test_matched_counts_include_absent_listings_and_unknown_exposures(self):
        first = estimate(self.db, self.spec, **self.inputs)[0]
        spec = self.series("alternate", 2*self.x)
        trial = estimate(self.db, replace(self.spec, candidate=spec), **self.inputs)[0]
        obs = trial.observations[0]
        missing = replace(obs, sample=replace(obs.sample, exposure=None))
        reread = replace(trial, observations=(missing, *trial.observations[2:]))
        paired = validate(first, self.spec, seed=38, trials=3, reread=reread)["reread"]
        self.assertEqual((paired["original_used"], paired["absent"], paired["unknown"], paired["matched"]),
                         (20, 1, 1, 18))
        self.assertAlmostEqual(paired["original"]["factor_return"], .013)
        self.assertAlmostEqual(paired["reread"]["factor_return"], .0065)
        with self.assertRaisesRegex(ValueError, "duplicate security"):
            validate(first, self.spec, seed=38, trials=3, reread=replace(trial, observations=(obs, obs)))

    def test_alternate_readings_keep_separate_evidence_in_the_export(self):
        alternate = self.series("alternate", 2*self.x)
        plan = freeze(self.db, self.spec, holdout="2026-01-06", seed=38, trials=3)
        folder = run(self.db, plan, reread=alternate, **self.inputs)
        summary = json.loads((folder / "trial.json").read_text())
        self.assertEqual(summary["reread_written"], self.db.read_feature(alternate.feature).written_at)
        with (folder / "exposures.csv").open() as file:
            row = next(csv.DictReader(file))
        self.assertNotEqual(row["reading_id"], row["reread_id"])
        self.assertEqual(self.db.read(row["reread_id"]).attributes["value"], float(row["reread_exposure"]))
        self.assertEqual(row["reread_available"], "2026-01-02T15:00:00Z")
