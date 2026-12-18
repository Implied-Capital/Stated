"""Compare saved covariance forecasts on identical held-out assets and portfolios."""

from dataclasses import asdict, dataclass
import math
import numpy as np

from ..utils.dates import _day
from ..features.imported import _stamp
from .stats import diebold_mariano, family_summary, qlike


@dataclass(frozen=True)
class Evaluation:
    first_close: str
    last_outcome: str
    min_obs: int = 60
    lags: int = 5


def _index(forecasts):
    result = {}
    for forecast in forecasts:
        key = (_stamp(forecast.close)[1], forecast.horizon)
        if key in result or key[0] is None or forecast.horizon not in (1, 21):
            raise ValueError("expected one forecast per close and horizon")
        result[key] = forecast
    return result


def _variance(forecast, positions, portfolio):
    indices = [positions[name] for name in portfolio]
    weights = np.array(list(portfolio.values()))
    beta = weights @ forecast.exposures[indices]
    total = beta @ forecast.factor_covariance @ beta + weights ** 2 @ forecast.specific_variance[indices]
    if len(indices) > 1 and forecast.peer_blocks:
        full = np.zeros(len(forecast.securities))
        full[indices] = weights
        return float(forecast.sigma().portfolio_var(full)[0])
    return float(total)


def _score(a, b, realized, rules, horizon):
    lags = max(horizon - 1, rules.lags)
    left, right = qlike(a, realized), qlike(b, realized)
    valid = np.isfinite(left) & np.isfinite(right)
    matched = np.where(valid, realized, np.nan)
    def clean(data):
        return {key: value if math.isfinite(value) else None for key, value in data.items()}
    return {"baseline": clean(family_summary(a, matched, rules.min_obs)),
            "candidate": clean(family_summary(b, matched, rules.min_obs)),
            "candidate_minus_baseline": clean(diebold_mariano(right, left, lags)), "lags": lags}


def _market_losses(sessions, closes):
    """Timely equal-weight loss on the preceding membership, with at least 80% coverage."""
    broad = np.full(len(sessions), np.nan)
    for t in range(1, len(sessions)):
        names = sessions[t-1].securities
        observed = []
        for name in names:
            r, at = sessions[t].returns.get(name, (None, None))
            if r is not None and _stamp(at)[1] == closes[t]:
                if isinstance(r, bool) or not math.isfinite(r):
                    raise ValueError(f"invalid return for {name}")
                observed.append(r)
        if observed and len(observed) >= .8 * len(names):
            broad[t] = -np.mean(observed)
    return broad


def _selloffs(sessions, closes, baseline):
    # Both models face exactly the same stress dates, known at the forecast close.
    losses = _market_losses(sessions, closes)
    shocks = np.full_like(losses, np.nan)
    for i in np.flatnonzero(np.isfinite(losses)):
        f = baseline.get((closes[i-1], 1))
        if f is None or set(f.securities) != set(sessions[i-1].securities):
            continue
        pos = {s: j for j, s in enumerate(f.securities)}
        v = _variance(f, pos, dict.fromkeys(pos, 1 / len(pos)))
        if math.isfinite(v) and v > 0:
            shocks[i] = losses[i] / math.sqrt(v)
    return np.convolve(shocks, np.ones(5))[:len(shocks)] > 1.5 * math.sqrt(5)


def _underestimation_e(observations, horizon):
    """Fixed-endpoint e-value for understated breach frequency or excess loss."""
    if not observations:
        return None
    # At the null each signal has conditional expectation at most one.
    # A bet b on a breach corresponds to a .01 + .99*b alternative rate.
    stakes = np.array([.0025, .01, .04])
    days, hits, excess = np.asarray(observations).T
    signals = np.column_stack((100 * hits, excess))
    increments = np.log1p((signals[:, :, None] - 1) * stakes)
    # Only multiply over disjoint windows. Preserve calendar offsets even
    # on sparse stress dates. Empty paths keep their initial value of one.
    capital = np.zeros((horizon, 2, len(stakes)))
    np.add.at(capital, days.astype(int) % horizon, increments)
    log_mean = np.logaddexp.reduce(capital.ravel()) - math.log(capital.size)
    return math.exp(min(log_mean, math.log(1e100)))


def _overlap_checks(windows, horizon, closes):
    """Summarize intersecting breach windows and all disjoint calendar offsets."""
    groups = []
    count = [0] * horizon
    hits = [0] * horizon
    total = 0.
    for i, amount in windows:
        count[i % horizon] += 1
        if amount <= 0:
            continue
        hits[i % horizon] += 1
        total += amount
        # The loss window is (i, i+h]. A gap of exactly h starts a new group.
        if not groups or groups[-1]["end"] <= i:
            groups.append(dict(start=i+1, end=i+horizon, breaches=1, excess=amount))
        else:
            groups[-1]["end"] = i+horizon
            groups[-1]["breaches"] += 1
            groups[-1]["excess"] += amount
    largest = None
    if groups:
        group = max(groups, key=lambda g: g["excess"])
        largest = dict(first=str(closes[group["start"]].date()), last=str(closes[group["end"]].date()),
                       breaches=group["breaches"], share=group["excess"]/total)
    rates = [b / n for b, n in zip(hits, count) if n]
    return dict(groups=len(groups), largest=largest, offsets=len(rates),
                min_rate=min(rates, default=None), max_rate=max(rates, default=None))


def _loss_checks(pairs, horizon, closes=None):
    hits = prior = calibrated = 0
    pinball = brier = excess = expected = 0.
    observations = []
    windows = []
    for i, forecast, loss in pairs:
        if not math.isfinite(loss):
            # Dropping a missing outcome can select on the loss itself.
            # Use the smallest possible evidence against the forecast.
            observations.append((i, 0., 0.))
            continue
        q, es = forecast.tail(.99)
        prior += not forecast.fitted
        calibrated += bool(forecast.calibrated)
        hits += loss > q
        pinball += (.99 if loss > q else -.01) * (loss - q)
        brier += (forecast.probability(.05) - (loss > .05)) ** 2
        amount = max(0., loss - q)
        windows.append((i, amount))
        excess += amount
        expected += .01 * (es - q)
        observations.append((i, loss > q, amount / (.01 * (es - q))))
    n = len(windows)
    return dict(paired=n, prior=prior, calibrated=calibrated, breaches=hits,
                pinball=pinball/n if n else None, brier=brier/n if n else None,
                excess_ratio=excess/expected if expected > 0 else None, missing=len(pairs)-n,
                underestimation_e=_underestimation_e(observations, horizon),
                overlap=_overlap_checks(windows, horizon, closes) if closes and horizon > 1 else None)


def _tail_scores(tails, books, starts, horizon, returns, selloffs, closes):
    rows = []
    for j, book in enumerate(books):
        scheduled = [(i, -float(r)) for i, r in zip(starts, returns[:, j])
                     if all(paths[book][horizon][i] is not None for paths in tails.values())]
        for model, paths in tails.items():
            pairs = [(i, paths[book][horizon][i], loss) for i, loss in scheduled]
            stress = [pair for pair in pairs if selloffs[pair[0]]]
            rows.append(dict(book=book, model=model, **_loss_checks(pairs, horizon, closes),
                             stress=_loss_checks(stress, horizon)))
    return rows


def compare(baseline, candidate, sessions, rules: Evaluation, *, portfolios=None, tails=None):
    """QLIKE on individual listings and optionally fixed, caller-supplied portfolios."""
    first = _day(rules.first_close, "first close")
    last = _day(rules.last_outcome, "last outcome")
    if (last <= first or type(rules.lags) is not int or rules.lags < 0
            or type(rules.min_obs) is not int or rules.min_obs < 1):
        raise ValueError("choose an ordered window, positive minimum count and nonnegative lag count")
    left, right = _index(baseline), _index(candidate)
    sessions = list(sessions)
    closes = [_stamp(session.close)[1] for session in sessions]
    if any(moment is None for moment in closes) or any(a.date() >= b.date() for a, b in zip(closes, closes[1:])):
        raise ValueError("supply trading closes in order")
    positions = [i for i, close in enumerate(closes) if first <= str(close.date()) <= last]
    if not positions or str(closes[positions[0]].date()) != first or str(closes[positions[-1]].date()) != last:
        raise ValueError("both endpoints must be trading dates")
    families = {"securities": {s: {s: 1.0} for i in positions[:-1] for s in sessions[i].securities}}
    if portfolios:
        for name, weights in portfolios.items():
            if not weights or any(not math.isfinite(w) or w == 0 for w in weights.values()):
                raise ValueError(f"give finite nonzero position weights for {name}")
        families["portfolios"] = portfolios
        if tails:
            selloffs = _selloffs(sessions, closes, left)
    results = {"evaluation": asdict(rules), "portfolios": portfolios or {}}
    for horizon in (1, 21):
        starts = positions[:-horizon]
        if not starts:
            results[str(horizon)] = {"unrun": "window_shorter_than_horizon"}
            continue
        scores = {}
        for family, books in families.items():
            sample = np.full((3, len(starts), len(books)), np.nan)
            missing_forecasts = 0
            for row, i in enumerate(starts):
                key = closes[i], horizon
                if key not in left or key not in right:
                    missing_forecasts += 1
                    continue
                a, b = left[key], right[key]
                convention = sessions[i].diagnostics.get("convention")
                if any(f.diagnostics.get("convention") != convention for f in (a, b)):
                    raise ValueError("return convention differs across forecasts or outcomes")
                ia = {s: j for j, s in enumerate(a.securities)}
                ib = {s: j for j, s in enumerate(b.securities)}
                common = ia.keys() & ib.keys() & set(sessions[i].securities)
                moves = {}
                for name in common:
                    values = [session.returns.get(name, (None, None))[0] for session in sessions[i+1:i+1+horizon]]
                    if all(value is not None and math.isfinite(value) for value in values):
                        moves[name] = sum(values)
                for column, weights in enumerate(books.values()):
                    if weights.keys() <= moves.keys():
                        sample[:, row, column] = (_variance(a, ia, weights), _variance(b, ib, weights),
                                                  sum(w * moves[s] for s, w in weights.items()))
            scores[family] = _score(*sample, rules, horizon) | {"missing_forecasts": missing_forecasts,
                                                               "scheduled": len(starts), "universe": len(books)}
            if family == "portfolios" and tails:
                scores[family]["tails"] = _tail_scores(tails, books, starts, horizon, sample[2], selloffs, closes)
        results[str(horizon)] = scores
    return results
