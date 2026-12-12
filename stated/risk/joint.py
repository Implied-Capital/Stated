"""Joint portfolio losses from synchronized, covariance-filtered shocks."""

from collections import deque
from dataclasses import dataclass

import numpy as np

from ..table_features import _stamp


def _blocks(groups):
    """Orthogonal directions for market, between-group and within-group moves."""
    n = len(groups)
    same = np.equal.outer(groups, groups)
    group = same / same.sum(axis=1, keepdims=True)
    market = np.full((n, n), 1 / n)
    result = [np.ones((n, 1)) / np.sqrt(n)]
    for projector in (group - market, np.eye(n) - group):
        values, basis = np.linalg.eigh(projector)
        if values[-1] > .5:
            result.append(basis[:, values > .5])
    return result


def _loading(covariance, blocks):
    """A square root with the market projected out before groups, then issuers."""
    remaining = (covariance + covariance.T) / 2
    pieces = []
    for basis in blocks:
        cross = remaining @ basis
        values, u = np.linalg.eigh(basis.T @ cross)
        if not np.all(np.isfinite(values) & (values > 0)):
            raise ValueError("joint risk needs positive definite covariance")
        piece = (cross @ u) / np.sqrt(values)
        remaining = remaining - piece @ piece.T
        pieces.append(piece @ u.T)
    return np.column_stack(pieces)


def _components(forecast, names, blocks):
    pos = {s: i for i, s in enumerate(forecast.securities)}
    if any(s not in pos for s in names):
        return None
    rows = [pos[s] for s in names]
    x = forecast.exposures[rows]
    d = np.sqrt(forecast.specific_variance[rows])
    corr = np.eye(len(rows))
    selected = {j: i for i, j in enumerate(rows)}
    for indices, matrix in forecast.peer_blocks:
        pairs = [(selected[j], i) for i, j in enumerate(indices) if j in selected]
        if pairs:
            here, there = zip(*pairs)
            corr[np.ix_(here, here)] = matrix[np.ix_(there, there)]
    return _loading(x @ forecast.factor_covariance @ x.T + corr * np.outer(d, d), blocks)


def _vector(securities, weights):
    if not weights or set(weights) - set(securities):
        raise ValueError("specify a book in the simulated universe")
    w = np.array([weights.get(s, 0.) for s in securities], float)
    if not np.isfinite(w).all() or not w.any():
        raise ValueError("give finite weights with a nonzero position")
    return w


@dataclass(frozen=True)
class Scenarios:
    securities: tuple
    returns: np.ndarray

    def loss(self, weights):
        return -(self.returns @ _vector(self.securities, weights))

    def probability(self, weights, threshold):
        if not np.isfinite(threshold):
            raise ValueError("give a finite loss threshold")
        return float(np.mean(self.loss(weights) > threshold))

    def tail(self, weights, confidence=.99):
        """VaR, ES and additive holding contributions to ES, including boundary mass."""
        loss = self.loss(weights)
        mass = len(loss) - confidence * len(loss)
        if not .5 < confidence < 1 or mass < 1:
            raise ValueError("give a confidence above 50% with at least one tail draw")
        k = int(np.ceil(confidence * len(loss))) - 1
        q = np.partition(loss, k)[k]
        above, tied = loss > q, loss == q
        include = (above + tied * ((mass - above.sum()) / tied.sum())) / mass
        means = -(include @ self.returns)
        contributions = {s: float(means[j] * weights[s]) for j, s in enumerate(self.securities) if s in weights}
        return float(q), float(include @ loss), contributions


def _radial(z):
    """Replace the upper radii by a generalized Pareto, keeping joint directions."""
    radius = np.linalg.norm(z, axis=1)
    threshold = np.quantile(radius, .95)
    tail = radius > threshold
    excess = radius[tail] - threshold
    if len(excess) < 40 or excess.std() == 0:
        raise ValueError("insufficient distinct extremes for joint risk")
    # Probability weighted moments. Bound shape for finite variance.
    b = np.mean(np.sort(excess) * np.linspace(1, 0, len(excess)))
    gap = max(excess.mean() - 2*b, .01 * excess.mean())
    shape = np.clip(2 - excess.mean() / gap, -.2, .35)
    scale = excess.mean() * (1 - shape)
    direction = z[tail] / radius[tail, None]
    z = z.copy()
    z[tail] = direction * (threshold + excess.mean())
    mean = z.mean(axis=0)
    z -= mean
    variance = excess.mean()**2 / (1 - 2*shape)
    cov = (z.T @ z + variance * (direction.T @ direction)) / len(z)
    values, u = np.linalg.eigh(cov)
    if values[0] <= 1e-10:
        raise ValueError("insufficient independent shocks")
    root = (u / np.sqrt(values)) @ u.T
    directions = np.zeros_like(z)
    directions[tail] = direction
    return z @ root, directions @ root, tail, shape, scale


def _calibrate(z, long, block):
    """Shrink log variance corrections toward zero. Rows end at their observation date."""
    groups = np.eye(block.max()+1)[block] / np.bincount(block)
    daily = z**2 @ groups
    targets = {1: daily, 21: long**2 @ groups}
    signed = np.clip(z[:, 0], -3, 3)
    scales = {}
    filtered = z.copy()
    feedback = np.empty_like(daily)
    for j, energy in enumerate(daily.T):
        signals = np.column_stack([np.clip(energy, 0, 16)-1, signed])
        sums = np.vstack([np.zeros(2), np.nancumsum(signals, axis=0)])
        columns = [np.ones(len(sums))]
        for w in (1, 5, 21, 126):
            power, market = ((sums - sums[np.maximum(np.arange(len(sums))-w, 0)]) / w).T
            columns.extend([np.log1p(power/2), market])
        x = np.column_stack(columns)
        for h, target in targets.items():
            # Forecast at t sees innovations through t. Label arrives at t+h.
            y = target[h-1:, j]
            valid = np.isfinite(y)
            a, y = x[:-h][valid], y[valid]
            penalty = np.diag([12.] + [100.]*(x.shape[1]-1)) * h
            beta = np.zeros(x.shape[1])
            for _ in range(5):
                residual = y * np.exp(np.clip(-a @ beta, -4, 4))
                beta += np.linalg.solve(a.T @ (a * residual[:, None]) + penalty,
                                        a.T @ (residual-1) - penalty @ beta)
            sd = np.exp(np.clip(.5 * (x @ beta), -np.log(2), np.log(2)))
            if h == 1:
                filtered[:, block == j] /= sd[:-1, None]
                feedback[:, j] = (sd[1:] / sd[:-1])**2
            scales.setdefault(h, []).append(sd[-1])
    return filtered, feedback, {h: np.array(v)[block] for h, v in scales.items()}


@dataclass(frozen=True)
class Joint:
    cutoff: str
    securities: tuple
    loadings: dict
    shocks: np.ndarray
    changes: np.ndarray
    block: np.ndarray
    long: np.ndarray

    def simulate(self, horizon=1, *, draws=10000, seed=0, event=None):
        """Draw the whole universe together. Use the native horizon's covariance."""
        if type(horizon) is not int or horizon not in (1, 21) or type(draws) is not int or draws <= 0:
            raise ValueError("give 1 or 21 sessions and a positive draw count")
        rng = np.random.default_rng(seed)
        filtered, feedback, scales = _calibrate(self.shocks, self.long, self.block)
        ok = np.isfinite(filtered).all(axis=1)
        z, directions, tail, shape, scale = _radial(filtered[ok])
        changes = np.clip(self.changes[ok] * feedback[ok], .5, 2.)
        changes /= changes.mean(axis=0)
        loading = self.loadings[horizon] * scales[horizon]
        risk = np.ones((draws, self.changes.shape[1]))
        total = np.zeros((draws, len(self.securities)))
        for day in range(horizon):
            # Stratify the first draw over historical dates.
            ix = (rng.permutation(((np.arange(draws) + rng.random(draws)) * len(z) / draws).astype(int))
                  if day == 0 else rng.integers(len(z), size=draws))
            innovation = z[ix]
            high = tail[ix]
            e = rng.exponential(size=int(high.sum()))
            excess = scale * (np.expm1(shape * e) / shape if abs(shape) > 1e-8 else e)
            innovation[high] += directions[ix[high]] * (excess - scale / (1-shape))[:, None]
            total += innovation * np.sqrt(risk)[:, self.block]
            if day + 1 < horizon:
                risk = .05 + .95 * risk * changes[ix]
        jump = 0.
        if event is not None:
            # Replace part of the covariance with one centered binary move.
            p, moves = event
            if not 0 < p < 1:
                raise ValueError("give an event probability strictly between zero and one")
            delta = _vector(self.securities, moves)
            v = np.linalg.solve(loading, delta) * np.sqrt(p*(1-p))
            if v @ v >= 1:
                raise ValueError("event exhausts the forecast covariance")
            loading -= np.outer(loading @ v, v) / (1 + np.sqrt(1 - v @ v))
            jump = ((rng.random(draws) < p) - p)[:, None] * delta
        return Scenarios(self.securities, (total / np.sqrt(horizon)) @ loading.T + jump)


def joint_forecasts(forecasts, sessions, groups):
    """One joint forecast per close for a fixed mapping of security ID to group.

    Yield None for gaps in coverage or during the initial history requirement.
    """
    names = tuple(sorted(groups))
    if not names:
        raise ValueError("specify securities and their groups")
    blocks = _blocks([groups[s] for s in names])
    block = np.repeat(np.arange(len(blocks)), [b.shape[1] for b in blocks])
    history = deque(maxlen=3780)
    window = deque(maxlen=21)
    previous = last = None
    missing = np.full(len(names), np.nan)
    stream = iter(forecasts)
    for session in sessions:
        now = _stamp(session.close)[1]
        if now is None or last and now.date() <= last.date():
            raise ValueError("supply increasing dated closes")
        if last is None:
            convention = session.diagnostics.get("convention")
        if session.diagnostics.get("convention") != convention:
            raise ValueError("return convention changed")
        loadings = {}
        for h in (1, 21):
            f = next(stream, None)
            if f is None or (_stamp(f.close)[1], f.horizon) != (now, h):
                raise ValueError("align both forecasts at each close")
            if (f.diagnostics.get("convention") != convention or set(f.securities) != set(session.securities)
                    or len(set(f.securities)) != len(f.securities)):
                raise ValueError("forecast and session differ")
            loadings[h] = _components(f, names, blocks)
        current = loadings[1]
        if previous is not None:
            shock = values = long = missing
            change = np.ones(len(blocks))
            rows = [session.returns.get(s, (None, None)) for s in names]
            if (previous[1] is not None and current is not None
                    and all(r is not None and _stamp(at)[1] == now for r, at in rows)):
                values = np.array([r for r, _ in rows], float)
                if not np.isfinite(values).all() or any(isinstance(r, bool) for r, _ in rows):
                    raise ValueError("expected finite returns")
                shock = np.linalg.solve(previous[1], values)
                def energy(b):
                    return np.bincount(block, weights=(b*b).sum(axis=0))
                change = energy(current) / energy(previous[1])
            window.append((previous[21], values))
            if len(window) == 21 and window[0][0] is not None:
                total = np.sum([v for _, v in window], axis=0)
                if np.isfinite(total).all():
                    long = np.linalg.solve(window[0][0], total)
            history.append((shock, change, long))
        previous, last = loadings, now
        if len(history) < 1000 or any(b is None for b in loadings.values()):
            yield None
            continue
        shocks, changes, long = map(np.array, zip(*history))
        if np.isfinite(shocks[:, 0]).sum() < 1000:
            yield None
            continue
        yield Joint(f.close, names, loadings, shocks, changes, block, long)
    if next(stream, None) is not None:
        raise ValueError("trailing forecasts")
