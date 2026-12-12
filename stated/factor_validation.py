"""Cross-sectional checks on a fixed daily sample, independent of graph writes."""

from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from random import Random

from .factor_fit import _paired, fit


def _split(sample, *, controls, normalize, issuer, seed):
    """An issuer's listings always land on the same side, even as membership changes."""
    sides = [[], []]
    for row in sample:
        token = f"{seed}/{issuer[row.security_id]}".encode()
        sides[sha256(token).digest()[0] % 2].append(row)
    scores = []
    for train, test in (sides, sides[::-1]):
        fitted = fit(train, controls=controls, normalize=normalize)
        result = {"train": len(train), "test": len(test)}
        if fitted.failure or not test:
            scores.append(result | {"failure": fitted.failure or "empty_test"})
            continue
        base, augmented, weight = 0.0, 0.0, 0.0
        for row in test:
            x = (1.0, *row.controls)
            z = (row.exposure - fitted.center) / fitted.scale
            first = sum(a * b for a, b in zip(fitted.baseline_coefficients, x, strict=True))
            second = sum(a * b for a, b in zip(fitted.augmented_coefficients, (*x, z), strict=True))
            base += row.weight * (row.outcome - first) ** 2
            augmented += row.weight * (row.outcome - second) ** 2
            weight += row.weight
        scores.append(result | {"baseline_error": base / weight, "augmented_error": augmented / weight})
    return scores


def _permutations(sample, *, controls, normalize, issuer, sector, seed, trials):
    if sector is None:
        return {"unrun": "no_sector_control"}
    if type(sector) is not int or not 0 <= sector < controls:
        raise ValueError("choose the index of a sector control")
    # One draw per issuer. Preserve all its listings, weights, controls and returns.
    values, groups = {}, defaultdict(list)
    for row in sample:
        company = issuer[row.security_id]
        label = row.controls[sector]
        pair = label, row.exposure
        if company in values and values[company] != pair:
            return {"unrun": "inconsistent_issuer_exposures"}
        if company not in values:
            values[company] = pair
            groups[label].append(company)
    if not any(len({values[c] for c in group}) > 1 for group in groups.values()):
        return {"unrun": "no_within_sector_variation"}
    random = Random(seed)
    null, failures = [], {}
    for trial in range(trials):
        assignments = {}
        for label in sorted(groups):
            names = sorted(groups[label])
            candidates = [values[name][1] for name in names]
            random.shuffle(candidates)
            assignments.update(zip(names, candidates, strict=True))
        shuffled = (replace(row, exposure=assignments[issuer[row.security_id]]) for row in sample)
        result = fit(shuffled, controls=controls, normalize=normalize)
        if result.failure:
            failures[trial] = result.failure
        null.append(result.incremental_r2)
    return {"issuers": len(values), "sectors": len(groups), "null": null, "failures": failures}


def _matched(sample, reread, *, controls, normalize):
    if reread is None:
        return {"unrun": "no_independent_reading"}
    alternate = {obs.sample.security_id: obs.sample for obs in reread.observations}
    if len(alternate) != len(reread.observations):
        raise ValueError("duplicate security in reread")
    matched, other = [], []
    absent, unknown = 0, 0
    for row in sample:
        second = alternate.get(row.security_id)
        if second is None:
            absent += 1
            continue
        if second.exposure is None:
            unknown += 1
            continue
        if replace(second, exposure=row.exposure) != row:
            raise ValueError("a reread must use the same returns, weights and controls")
        matched.append(row)
        other.append(second)
    counts = {"original_used": len(sample), "absent": absent, "unknown": unknown, "matched": len(matched)}
    if not matched:
        return counts | {"unrun": "no_matched_readings"}

    def outcome(rows):
        result = fit(rows, controls=controls, normalize=normalize)
        return {"failure": result.failure, "factor_return": result.factor_return, "incremental_r2": result.incremental_r2}

    return counts | {"original": outcome(matched), "reread": outcome(other)}


def validate(day, experiment, *, seed, trials=99, sector=None, reread=None):
    """Check a single return date. For sector tests use a categorical code or indicator control."""
    if type(seed) is not int or type(trials) is not int or trials < 1:
        raise ValueError("give an integer seed and positive trial count")
    if reread is not None and (day.decision_date, day.return_date) != (reread.decision_date, reread.return_date):
        raise ValueError("a reread must cover the same interval")
    if reread is not None:
        definitions = {obs.candidate.definition_id for obs in day.observations}
        if any(obs.candidate.definition_id in definitions for obs in reread.observations):
            raise ValueError("a reread needs a separate definition")
        original = {obs.candidate.decision.security_id: obs.candidate.decision for obs in day.observations}
        if any(original.get(obs.sample.security_id) != obs.candidate.decision for obs in reread.observations):
            raise ValueError("a reread must use the same security mappings")
    result = {"date": day.return_date, "seed": seed, "trials": trials, "sector": sector,
              "eligible": day.result.eligible, "used": day.result.used}
    if day.result.failure:
        return result | {"unrun": day.result.failure}
    controls = len(experiment.controls)
    rows, _ = _paired((obs.sample for obs in day.observations), controls)
    issuer = {obs.sample.security_id: obs.candidate.decision.issuer_id for obs in day.observations}
    options = {"controls": controls, "normalize": experiment.normalize}
    if fit(rows, **options).factor_return != day.result.factor_return:
        raise ValueError("settings do not reproduce the original estimate")
    checks = _permutations(rows, **options, issuer=issuer, sector=sector, seed=seed, trials=trials)
    if "null" in checks and not checks["failures"]:
        checks["tail_fraction"] = (1 + sum(score >= day.result.incremental_r2 for score in checks["null"])) / (1 + trials)
    return result | {"permutations": checks, "split": _split(rows, **options, issuer=issuer, seed=seed),
                     "reread": _matched(rows, reread, **options)}
