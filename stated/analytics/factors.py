"""Estimate daily returns to a candidate exposure on adjacent supplied trading closes."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from .exposures import Exposure, ExposureSpec, exposures
from .factor_fit import Fit, Sample, fit
from .market import closes, decisions, _returns
from ..features.imported import _stamp


@dataclass(frozen=True)
class Experiment:
    candidate: ExposureSpec
    controls: tuple[ExposureSpec, ...] = ()
    weight: ExposureSpec | None = None
    residual_returns: bool = False
    normalize: bool = False


@dataclass(frozen=True)
class Observation:
    candidate: Exposure
    controls: tuple[Exposure, ...]
    weight: Exposure | None
    return_date: str
    return_row: int | None
    return_known: str | None
    sample: Sample


@dataclass(frozen=True)
class Day:
    decision_date: str
    return_date: str
    excluded: dict[str, int]
    observations: tuple[Observation, ...]
    result: Fit


def estimate(store, experiment: Experiment, *, calendar, membership, tradability, returns, convention):
    """Fit every adjacent session pair. Membership at the start determines the sample, even for exits."""
    if type(experiment.residual_returns) is not bool or bool(experiment.controls) == experiment.residual_returns:
        raise ValueError("supply baseline controls or select residual_returns with no controls")
    sessions = closes(store, calendar)
    if len(sessions) < 2:
        raise ValueError("need at least two trading closes")
    days = list(sessions)
    following = dict(zip(days[:-1], days[1:], strict=True))
    eligible, excluded = [], defaultdict(Counter)
    for decision in decisions(store, calendar=calendar, membership=membership, tradability=tradability):
        if decision.date not in following:
            continue
        if decision.excluded:
            excluded[decision.date][decision.excluded] += 1
        else:
            eligible.append(decision)
    candidate = exposures(store, experiment.candidate, eligible)
    controls = [exposures(store, spec, eligible) for spec in experiment.controls]
    weights = exposures(store, experiment.weight, eligible) if experiment.weight else [None] * len(eligible)
    outcomes = _returns(store, sessions, returns, convention)
    for (day, _), (number, _, known) in outcomes.items():
        _, stamp = _stamp(known)
        if stamp and stamp < sessions[day]:
            raise ValueError(f"returns row {number} predates its closing price")
    panel = defaultdict(list)
    for i, row in enumerate(eligible):
        end = following[row.date]
        number, value, known = outcomes.get((end, row.security_id), (None, None, None))
        baseline = tuple(column[i] for column in controls)
        weight = weights[i]
        sample = Sample(row.security_id, candidate[i].value, value, tuple(item.value for item in baseline),
                        weight.value if weight else 1.0)
        panel[row.date].append(Observation(candidate[i], baseline, weight, end, number, known, sample))
    result = []
    for day, end in following.items():
        observations = tuple(panel[day])
        fitted = fit((item.sample for item in observations), controls=len(controls), normalize=experiment.normalize)
        result.append(Day(day, end, dict(excluded[day]), observations, fitted))
    return result
