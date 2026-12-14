"""Reconcile synchronized return scenarios against pooled terminal loss histories."""

from collections import deque
from dataclasses import dataclass

import numpy as np

from ..table_features import _stamp
from .scoring import _variance


def _signals(returns, daily, native, horizon):
    """At t compare today's move with yesterday's forecast, including market direction."""
    z = np.zeros_like(returns)
    z[1:] = returns[1:] / daily[:-1]
    energy = np.minimum(z*z, 16.)
    signed = np.clip(z[:, :1], -3., 3.)

    def mean(values, window):
        total = np.vstack([np.zeros(values.shape[1]), np.cumsum(values, axis=0)])
        count = np.arange(1, len(total))
        return (total[1:] - total[np.maximum(count-window, 0)]) / np.minimum(count, window)[:, None]

    columns = [np.ones_like(z)]
    for w in (1, 5, 21, 126):
        columns.append(np.log(.5 + .5 * mean(energy, w)))
        if w <= 21:
            columns.append(np.broadcast_to(mean(signed, w), z.shape))
    recent = np.sqrt(horizon * mean(returns**2, 126))
    columns.append(np.log(np.clip(recent / native, .25, 4.)))
    return np.stack(columns, axis=2).transpose(1, 0, 2)


def _response(x, ratio, local, pool, scores):
    """Solve for multiple right hand sides, eliminating the per-book blocks."""
    curvature = 14 * ratio * (1-ratio)
    h = x.swapaxes(1, 2) @ (x * curvature[:, :, None]) + np.diag(local)
    own = np.linalg.solve(h, scores)
    response = np.linalg.solve(h, np.broadcast_to(np.diag(local), h.shape))
    common = np.linalg.solve(np.diag(1/pool) - response.mean(axis=0), own.mean(axis=0))
    return own + response @ common


def _fit(x, y, horizon, current):
    """Student-t(6) log scale regression. Shrink each coefficient toward a shared one."""
    k, _, p = x.shape
    # Each date gets one panel's weight. Discount overlapping terminal labels.
    local = horizon * np.array([25.] + [256.] * (p-1))
    shared = horizon * np.array([9.] + [64.] * (p-1))
    pool = local / (local + shared)
    beta = np.zeros((k, p))
    for _ in range(12):
        log_scale = np.einsum("ktp,kp->kt", x, beta)
        ratio = y*y / (y*y + 4 * np.exp(np.clip(2*log_scale, -20, 20)))
        gradient = np.einsum("ktp,kt->kp", x, 7*ratio - 1)
        gradient -= local * (beta - pool * beta.mean(axis=0))
        step = _response(x, ratio, local, pool, gradient[:, :, None])[:, :, 0]
        if np.abs(step).max() < 1e-6:
            break
        beta += step / max(1., np.abs(step).max() / .5)
    else:
        raise ValueError("conditional scale fit failed to converge")

    # Linearize reweighting contiguous quarters. Move all books on the
    # same dates together. Hold the centering and predictor history fixed.
    scores = x * (7*ratio - 1)[:, :, None]
    edges = np.arange(0, y.shape[1], 63)
    sums = np.add.reduceat(scores - scores.mean(axis=1, keepdims=True), edges, axis=1)
    influence = _response(x, ratio, local, pool, sums.transpose(0, 2, 1))
    sensitivity = np.linalg.norm(np.einsum("kp,kpb->kb", current, influence), axis=1)
    return beta, sensitivity


def _quantiles(raw, errors, horizon):
    """Match filtered terminal ranks, retaining scenario tail spacings past the join."""
    m = len(raw)
    n = len(errors)
    ranks = (np.arange(m) + .5) / m
    edge = max(.01, 10/n)
    low, high = np.searchsorted(ranks, [edge, 1-edge])
    observed = np.sort(errors, axis=0)
    mass = n / (n + 500*horizon)
    targets = np.empty_like(raw)
    for j, column in enumerate(raw.T):
        order = np.argsort(column)
        base = column[order]
        base = base / base.std()
        empirical = np.interp(ranks, (np.arange(n) + .5) / n, observed[:, j])
        correction = empirical - base
        correction[:low] = correction[low]
        correction[high:] = correction[high-1]
        values = base + mass * correction
        # Assign a common target to tied values, independent of draw order.
        if np.any(np.diff(base) == 0):
            starts = np.r_[0, np.flatnonzero(np.diff(base)) + 1]
            counts = np.diff(np.r_[starts, m])
            values = np.repeat(np.add.reduceat(values, starts) / counts, counts)
        targets[order, j] = values - values.mean()
    return targets


@dataclass(frozen=True)
class Calibration:
    weights: np.ndarray
    horizon: int
    scale: np.ndarray
    errors: np.ndarray
    sensitivity: np.ndarray

    def apply(self, scenarios):
        """Move each joint draw once, using all portfolio targets together."""
        draws = np.asarray(scenarios, float)
        if (draws.ndim != 2 or draws.shape[1] != self.weights.shape[1] or len(draws) < 100
                or not np.isfinite(draws).all()):
            raise ValueError("give at least 100 finite, aligned return scenarios")
        prior = draws - draws.mean(axis=0)
        raw = prior @ self.weights.T
        sd = raw.std(axis=0)
        if not np.all(np.isfinite(sd) & (sd > 0)) or np.any(np.ptp(raw, axis=0) == 0):
            raise ValueError("each projection needs varying scenario returns")
        target = self.scale * _quantiles(raw, self.errors, self.horizon)
        # Ridge projection in units of original risk. Work in the span of the
        # scenarios so exact linear hedges stay intact even at deficient rank.
        z = raw / sd
        gram = (z.T @ z) / len(draws)
        cross = (z.T @ prior) / len(draws)
        # Duplicated directions should not overwhelm the prior. Discount
        # unstable estimates relative to the 0.20 log-scale intercept prior.
        overlap = np.sum(gram**2, axis=1)
        penalty = overlap * (1 + (self.sensitivity / .2)**2)
        gain = np.linalg.solve(gram + np.diag(penalty), cross)
        return prior + ((target - raw) / sd) @ gain


def fit_calibration(returns, covariance, weights, horizon=1):
    """Fit at the final close. First projection is the market.

    Returns end at each close. Covariance has axes close, horizon (1, 21),
    security and security. Weights are fixed rows in the same security order.
    """
    r, c, w = (np.asarray(a, float) for a in (returns, covariance, weights))
    if type(horizon) is not int or horizon not in (1, 21):
        raise ValueError("expected one or 21 sessions")
    if (r.ndim != 2 or c.shape != (len(r), 2, r.shape[1], r.shape[1])
            or w.ndim != 2 or not len(w) or w.shape[1] != r.shape[1]):
        raise ValueError("align history, forecasts and portfolio weights")
    first = max(0, len(r) - 3780 - horizon - 126)
    r, c = r[first:], c[first:]
    if not all(np.isfinite(a).all() for a in (r, c, w)):
        raise ValueError("expected finite inputs")
    if not np.allclose(c, c.swapaxes(2, 3), rtol=1e-8, atol=1e-12):
        raise ValueError("expected symmetric covariance")
    variance = ((c @ w.T) * w.T).sum(axis=2)
    return _calibration(r, variance, w, horizon)


def _calibration(r, variance, w, horizon):
    if len(r) < 126 + 504 + horizon:
        raise ValueError("need 126 warmup closes and 504 complete labels")
    if not np.all(np.isfinite(variance) & (variance > 0)):
        raise ValueError("need positive projected variances")
    daily, long = np.sqrt(variance).transpose(1, 0, 2)
    native = daily if horizon == 1 else long
    pnl = r @ w.T
    x = _signals(pnl, daily, native, horizon)[:, 126:]
    windows = np.lib.stride_tricks.sliding_window_view(pnl[127:], horizon, axis=0)
    y = windows.sum(axis=2) / native[126:-horizon]
    y -= y.mean(axis=0)
    if not np.all(np.isfinite(y)) or np.any(np.ptp(y, axis=0) == 0):
        raise ValueError("each calibration book needs varying terminal returns")
    beta, sensitivity = _fit(x[:, :-horizon], y.T, horizon, x[:, -1])
    adjustment = np.einsum("ktp,kp->tk", x, beta)
    scale = np.exp(np.clip(adjustment, -np.log(2.), np.log(2.)))
    return Calibration(w.copy(), horizon, native[-1] * scale[-1], y / scale[:-horizon], sensitivity)


def portfolio_calibration(forecasts, sessions, securities, books, horizon=1):
    """Calibrate at the final session, in the supplied scenario column order.

    Books are mappings of security IDs to signed weights, market first.
    Restart the history at a missing leg or return unavailable at its close.
    """
    names, books = tuple(securities), tuple(books)
    if type(horizon) is not int or horizon not in (1, 21):
        raise ValueError("expected one or 21 sessions")
    if not names or len(set(names)) != len(names) or not books:
        raise ValueError("supply distinct scenario securities and calibration books")
    if any(not b or set(b) - set(names) for b in books):
        raise ValueError("align books with scenario securities")
    w = np.array([[b.get(s, 0.) for s in names] for b in books], float)
    if not np.isfinite(w).all() or not w.any(axis=1).all():
        raise ValueError("each book needs finite weights and a nonzero position")
    history = deque(maxlen=126 + 3780 + horizon)
    stream = iter(forecasts)
    last = None
    for session in sessions:
        now = _stamp(session.close)[1]
        if now is None or (last and now.date() <= last.date()):
            raise ValueError("supply increasing trading closes")
        if last is None:
            convention = session.diagnostics.get("convention")
        last = now
        variance = []
        covered = set(names) <= set(session.securities)
        for h in (1, 21):
            f = next(stream, None)
            if f is None or (_stamp(f.close)[1], f.horizon) != (now, h):
                raise ValueError("need aligned forecasts at both horizons")
            pos = {s: i for i, s in enumerate(f.securities)}
            if (len(pos) != len(f.securities) or set(pos) != set(session.securities)
                    or session.diagnostics.get("convention") != convention
                    or f.diagnostics.get("convention") != convention):
                raise ValueError("inconsistent universe or return convention")
            if covered:
                variance.append([_variance(f, pos, book) for book in books])
        rows = [session.returns.get(s, (None, None)) for s in names]
        if not covered or any(r is None or _stamp(at)[1] != now for r, at in rows):
            history.clear()
            continue
        if any(isinstance(r, bool) or not np.isfinite(r) for r, _ in rows):
            raise ValueError("expected finite returns")
        history.append(([r for r, _ in rows], variance))
    if next(stream, None) is not None:
        raise ValueError("trailing forecasts")
    if not history:
        raise ValueError("no complete history through final close")
    r, variance = map(np.asarray, zip(*history))
    return _calibration(r, variance, w, horizon)
