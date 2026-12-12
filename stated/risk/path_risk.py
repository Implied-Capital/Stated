"""Research-only 21-session loss distributions for fixed, signed books."""

from dataclasses import dataclass
import math

import numpy as np

from .option_filter import Adjustment
from .option_tails import _Loss, _both


def _project(forecast, weights, benchmark, adjustment):
    """Separate the benchmark, then allocate orthogonal risk by innovation source."""
    x, f = forecast.exposures, forecast.factor_covariance
    d = forecast.specific_variance
    peers = np.zeros(len(d), bool)
    cm = x @ (f @ (benchmark @ x)) + d*benchmark
    for rows, correlation in forecast.peer_blocks:
        peers[rows] = True
        sd = np.sqrt(d[rows])
        cm[rows] += sd * (correlation @ (sd*benchmark[rows])) - d[rows]*benchmark[rows]
    variance = benchmark @ cm
    if not 0 < variance < math.inf:
        raise ValueError("expected positive benchmark variance")
    beta = cm / variance
    loading = weights @ beta
    residual = weights - np.outer(loading, benchmark)

    if adjustment.stocks:
        diag = ((x @ f)*x).sum(1) + d
        share = np.clip(beta*cm/diag, 0., 1.)
        for j, name in enumerate(forecast.securities):
            if name in adjustment.stocks:
                weight, ratio = adjustment.stocks[name]
                if not (0 <= weight <= 1 and .25 <= ratio <= 4):
                    raise ValueError("invalid stock variance adjustment")
                gap = (ratio - 1 - share[j]*(adjustment.market-1))/max(1-share[j], .25)
                residual[:, j] *= math.sqrt(1 + .5*weight*np.clip(gap, -.75, 3.))
        # Heterogeneous adjustments should not reintroduce benchmark risk.
        residual -= np.outer(residual @ beta, benchmark)

    # Use the symmetric factor square root so correlated factors contribute
    # without an arbitrary Cholesky ordering. Split columns, never cross terms.
    eigen, vectors = np.linalg.eigh(f)
    if eigen.min() < -1e-12:
        raise ValueError("expected positive semidefinite factor covariance")
    root = (vectors * np.sqrt(np.maximum(eigen, 0.))) @ vectors.T
    factors = (residual @ x) @ root
    block = np.array(forecast.blocks)
    style = block == "style"
    peer = np.isin(block, ("peers", "unnamed"))
    parts = [factors[:, mask] for mask in (~(style | peer), style, peer)]
    parts.append(residual[:, ~peers] * np.sqrt(d[~peers]))
    covariance = np.array([a @ a.T for a in parts])
    for rows, correlation in forecast.peer_blocks:
        r = residual[:, rows] * np.sqrt(d[rows])
        covariance[2] += r @ correlation @ r.T
    return loading * math.sqrt(variance), covariance


@dataclass(frozen=True)
class _Forecast:
    names: tuple
    mass: np.ndarray
    mean: np.ndarray
    covariance: np.ndarray

    def loss(self, name):
        i = self.names.index(name)
        return _Loss(self.mass, self.mean[:, i], np.sqrt(self.covariance[:, i, i]))

    def joint_probability(self, left, x, right, y):
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("give finite loss thresholds")
        a, b = self.loss(left), self.loss(right)
        cov = self.covariance[:, self.names.index(left), self.names.index(right)]
        args = zip((x-a.mean)/a.scale, (y-b.mean)/b.scale, cov/(a.scale*b.scale))
        return float(self.mass @ [_both(*z) for z in args])


def path_risk(forecast, portfolios, benchmark, paths, *, common, residual, adjustment=None):
    """Apply a shared path library and physical variance multipliers to all books."""
    names = forecast.securities
    if (forecast.horizon != 21 or not portfolios or "options" in forecast.settings
            or len(set(names)) != len(names) or not 0 < common < math.inf
            or not 0 < residual < math.inf):
        raise ValueError("use books, positive scales and a 21-session forecast without options")
    adjustment = adjustment or Adjustment(forecast.close)
    if (adjustment.close != forecast.close or adjustment.stocks.keys() - set(names)
            or not .5 <= adjustment.market <= 2 or not -.1 <= adjustment.tilt <= .1):
        raise ValueError("use matching option signals from this close")

    def vector(book):
        if book.keys() - set(names) or any(isinstance(x, bool) or not math.isfinite(x) for x in book.values()):
            raise ValueError("give finite weights on covered securities")
        return [book.get(name, 0.) for name in names]

    a = np.array(vector(benchmark))
    if a.min() < 0 or not math.isclose(a.sum(), 1.):
        raise ValueError("use long benchmark weights summing to one")
    w = np.array([vector(book) for book in portfolios.values()])
    load, blocks = _project(forecast, w, a, adjustment)
    mass, mean, variance, energies = paths.states(forecast.close, adjustment.tilt)
    load *= math.sqrt(common * adjustment.market)
    cov = variance[:, None, None] * np.outer(load, load)
    cov += residual * np.einsum("ij,jkl->ikl", energies, blocks)
    if not np.isfinite(cov).all() or np.any(cov.diagonal(axis1=1, axis2=2) <= 0):
        raise ValueError("each book needs positive variance in every state")
    return _Forecast(tuple(portfolios), mass, np.outer(mean, load), cov)
