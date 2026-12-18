"""Local factor trials kept beside a research database, outside the graph."""

import csv
from dataclasses import asdict, dataclass, replace
from datetime import datetime, UTC
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..utils.dates import _day
from .factor_validation import validate
from .factors import Experiment, estimate


@dataclass(frozen=True)
class Plan:
    experiment: Experiment
    holdout: str
    seed: int
    trials: int
    sector: int | None
    created: str


def freeze(store, experiment, *, holdout, seed, trials=99, sector=None):
    """Resolve definition keys once so replacement definitions cannot silently change the sample."""
    def pin(spec):
        return replace(spec, feature=store.read_feature(spec.feature).id)
    bound = replace(experiment, candidate=pin(experiment.candidate),
                    controls=tuple(pin(spec) for spec in experiment.controls),
                    weight=pin(experiment.weight) if experiment.weight else None)
    return Plan(bound, _day(holdout, "holdout"), seed, trials, sector, datetime.now(UTC).isoformat())


def _write_json(path, value):
    path.write_text(json.dumps(value, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def _export(folder, days, plan, definition, reread):
    metrics, period_counts = [], {"development": 0, "holdout": 0}
    with (folder / "exposures.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["close", "return_date", "security_id", "issuer_id", "membership_row", "tradability_row",
                         "exposure", "reason", "subject_id", "reading_id", "reading_date", "available", "member_id",
                         "weight", "weight_reading", "return", "return_row", "return_known", "controls", "control_readings",
                         "reread_exposure", "reread_reason", "reread_id", "reread_available"])
        for day in days:
            period = "holdout" if day.return_date >= plan.holdout else "development"
            period_counts[period] += 1
            alternate = reread.get(day.return_date)
            candidates = ({obs.sample.security_id: obs.candidate for obs in alternate.observations}
                          if alternate else {})
            diagnostic = validate(day, plan.experiment, seed=plan.seed, trials=plan.trials, sector=plan.sector,
                                  reread=alternate)
            metrics.append({"decision_date": day.decision_date, "return_date": day.return_date, "period": period,
                            "predates_definition": day.decision_date < definition.written_at[:10],
                            "excluded": day.excluded, "fit": asdict(day.result), "validation": diagnostic})
            for item in day.observations:
                row = item.candidate
                decision = row.decision
                second = candidates.get(decision.security_id)
                writer.writerow([decision.close, day.return_date, decision.security_id, decision.issuer_id,
                                 decision.membership_row, decision.tradability_row, row.value, row.reason, row.subject_id,
                                 row.reading_id, row.reading_date, row.available, row.member_id, item.sample.weight,
                                 item.weight.reading_id if item.weight else None, item.sample.outcome,
                                 item.return_row, item.return_known, json.dumps(item.sample.controls),
                                 json.dumps([control.reading_id for control in item.controls]),
                                 second.value if second else None, second.reason if second else None,
                                 (second.member_id or second.reading_id) if second else None,
                                 second.available if second else None])
    with (folder / "returns.csv").open("w", encoding="utf-8", newline="") as file:
        fields = ["decision_date", "return_date", "period", "predates_definition", "eligible", "covered", "used",
                  "factor_return", "incremental_r2", "overlap_r2", "failure"]
        writer = csv.DictWriter(file, fields, extrasaction="ignore")
        writer.writeheader()
        for row in metrics:
            writer.writerow(row | row["fit"])
    _write_json(folder / "diagnostics.json", metrics)
    return {"intervals": period_counts, "failed_days": sum(bool(day.result.failure) for day in days),
            "predates_definition": any(row["predates_definition"] for row in metrics)}


def run(store, plan: Plan, *, calendar, membership, tradability, returns, convention, reread=None):
    """Record an attempt, even on invalid inputs. Never write to the research graph."""
    if store._path is None:
        raise ValueError("use a file-backed research database to save trials")
    root = store._path.with_name(store._path.name + ".factors")
    root.mkdir(exist_ok=True)
    identifier = uuid4().hex
    output = root / identifier
    inputs = dict(calendar=calendar, membership=membership, tradability=tradability, returns=returns)
    summary = {"id": identifier, "created": datetime.now(UTC).isoformat(), "plan": asdict(plan),
               "prior_trials": sum(1 for path in root.glob("*/trial.json") if not path.parent.name.startswith(".")),
               "convention": convention, "as_of": store.as_of, "sources": inputs, "status": "failed"}
    with TemporaryDirectory(prefix=".building-", dir=root) as tmp:
        folder = Path(tmp)
        try:
            definition = store.read_feature(plan.experiment.candidate.feature)
            summary["feature"] = definition.key
            summary["definition_written"] = definition.written_at
            summary["retrospective_holdout"] = plan.holdout <= plan.created[:10]
            summary["layers"] = [asdict(layer) for layer in store.layers()]
            summary["source_hashes"] = {name: store.source_fingerprint(source)[0] for name, source in inputs.items()}
            days = estimate(store, plan.experiment, **inputs, convention=convention)
            alternative = {}
            if reread is not None:
                spec = replace(reread, feature=store.read_feature(reread.feature).id)
                summary["reread"] = asdict(spec)
                summary["reread_written"] = store.read_feature(spec.feature).written_at
                other = replace(plan.experiment, candidate=spec)
                alternative = {day.return_date: day for day in estimate(store, other, **inputs, convention=convention)}
            summary.update(_export(folder, days, plan, definition, alternative))
            if summary["failed_days"] == len(days):
                summary["error"] = "no estimable days"
            else:
                summary["status"] = "partial" if summary["failed_days"] else "complete"
        except (ValueError, KeyError) as error:
            summary["error"] = str(error)
            for path in folder.iterdir():
                path.unlink()
        _write_json(folder / "trial.json", summary)
        folder.rename(output)
    return output
