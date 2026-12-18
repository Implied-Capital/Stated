"""Filtered historical paths with a block Bayesian bootstrap for parameter risk."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.optimize import minimize
from scipy.signal import lfilter

from ..features.imported import _stamp


def _energy(x, market):
    # Remove market exposure separately in each historical series.
    x = x - x.mean(axis=0)
    x -= np.outer(market, (market @ x)/(market @ market))
    variance = (x*x).mean(axis=0)
    if variance.min() <= 0:
        raise ValueError("each series needs nonzero residual variation")
    return (x*x/variance).mean(axis=1)


def _filter(energy, downside, weight, market):
    def innovations(params):
        shock, leverage, pull = params
        persistence = 1 - shock - .5*leverage - pull
        news = (shock + leverage*downside)*energy + pull
        var = lfilter([1.], [1., -persistence], news, zi=[persistence])[0]
        return np.r_[1., var[:-1]]

    def objective(params):
        var = innovations(params)
        ratio = energy / var
        # Standardized t(7) likelihood for market moves, Gaussian quasi-
        # likelihood for the mean energy across residual series.
        error = 8*np.log1p(ratio/5) if market else ratio
        return weight[252:] @ (np.log(var[252:]) + error[252:])

    bounds = [(.001, .3), (0., .5) if market else (0., 0.), (.001, .2)]
    fit = minimize(objective, [.04, .09 if market else 0., .0125],
                   bounds=bounds, method="L-BFGS-B")
    if not fit.success:
        raise ValueError(f"variance filter failed to converge: {fit.message}")
    return fit.x, innovations(fit.x)


def _paths(shock, params, market):
    # Innovations are consecutive, so a jump and its follow-through remain
    # together. Each path starts in today's conditional variance units.
    a, g, pull = params
    windows = np.lib.stride_tricks.sliding_window_view(shock[252:], 21)
    total = np.zeros(len(windows))
    variance = np.ones(len(windows))
    for z in windows.T:
        if market:
            total += np.sqrt(variance)*z
            energy = z*z
        else:
            total += variance*z
            energy = z
        variance = pull + variance * (1-pull-a-.5*g + (a+g*(z > 0))*energy)
    return total


def _compress(weight, loss, industry, style):
    # Preserve the first two market moments within narrow tail bins and
    # retain distinct industry-heavy and style-heavy shocks within each.
    order = np.argsort(loss)
    rank = np.cumsum(weight[order]) - .5*weight[order]
    edges = np.array([.001, .002, .005, .01, .02, .05, .10, .20, .35, .50])
    cuts = np.searchsorted(rank, np.r_[edges, 1-edges[-2::-1]])
    result = []
    for ids in np.split(order, cuts):
        ratio = industry[ids] / style[ids]
        for i in np.array_split(ids[ratio.argsort()], 2):
            p = weight[i].sum()
            w = weight[i]/p
            m = w @ loss[i]
            result.append([p, m, w @ (loss[i]-m)**2, w @ industry[i], w @ style[i]])
    states = np.array(result)
    if not np.isfinite(states).all() or np.any(states[:, 2:] <= 0):
        raise ValueError("need variation in historical tails and residuals")
    return states


@dataclass(frozen=True)
class PathLibrary:
    """Fit once on a dated training sample. Positive market observations are losses."""
    known: str
    bins: np.ndarray
    parameters: np.ndarray

    @classmethod
    def fit(cls, known, losses, industries, styles, *, seed=276):
        m = np.asarray(losses, float)
        sectors, factors = np.asarray(industries, float), np.asarray(styles, float)
        if (_stamp(known)[1] is None or m.ndim != 1 or len(m) < 3000
                or not np.isfinite(m).all() or m.std() == 0 or any(
                    x.ndim != 2 or not x.shape[1] or len(x) != len(m) or not np.isfinite(x).all()
                    for x in (sectors, factors))):
            raise ValueError("supply at least 3000 aligned daily observations and an availability timestamp")
        m = (m - m.mean())/m.std()
        data = [m*m, _energy(sectors, m), _energy(factors, m)]
        rng = np.random.default_rng(seed)
        scenarios, parameters = [], []
        # Stratify the exponential weights of each historical block across
        # draws. A rare crisis block should not disappear by chance from a
        # small integration sample. Share the draws across all risk sources.
        draws, blocks = 64, (len(m)+251)//252
        u = (np.arange(draws)[:, None] + rng.random((draws, blocks))) / draws
        for row in rng.permuted(u, axis=0):
            weights = np.repeat(-np.log1p(-row), 252)[:len(m)]
            weights /= weights.sum()
            probability = weights[252:-20] / weights[252:-20].sum()
            totals, draw = [], []
            for j, energy in enumerate(data):
                params, v = _filter(energy, m > 0, weights, j == 0)
                draw.append(params)
                z = m/np.sqrt(v) if j == 0 else energy/v
                totals.append(_paths(z, params, j == 0))
            scenarios.append(np.array([probability/draws, *totals]))
            parameters.append(draw)
        weight, loss, industry, style = np.hstack(scenarios)
        loss -= weight @ loss
        loss /= math.sqrt(weight @ (loss*loss))
        industry /= weight @ industry
        style /= weight @ style
        return cls(known, _compress(weight, loss, industry, style), np.array(parameters))

    def states(self, close, tilt=0.):
        _, cutoff = _stamp(close)
        if cutoff is None or _stamp(self.known)[1] > cutoff or not -.1 <= tilt <= .1:
            raise ValueError("use available history and a bounded skew signal")
        p, m, v, industry, style = self.bins.T
        # Change relative downside scale but leave the physical variance in
        # charge of total risk. Recenter to avoid a spurious return forecast.
        scale = np.exp(tilt * np.sign(m))
        mean = m*scale
        mean -= p @ mean
        variance = v*scale**2
        total = p @ (variance + mean*mean)
        # No historical peer or stock panels are required. Pool their energy
        # toward the common dispersion level, more strongly for peers.
        dispersion = np.sqrt(industry*style)
        peer = dispersion/(p @ dispersion)
        specific = .5 + .5*peer
        return p, mean/math.sqrt(total), variance/total, np.column_stack([industry, style, peer, specific])
