"""Experimental joint loss forecasts from time-stamped option summaries."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.integrate import quad
from scipy.optimize import brentq
from scipy.special import stdtr, stdtrit

from ..features.imported import _stamp


@dataclass(frozen=True)
class Strip:
    """Total fractional variances to expiry and optional log put/call IV spread."""
    observed: str
    sessions: float
    variance: float
    atm: float
    skew: float = 0.

    def rate(self, close, low, high):
        day, seen = _stamp(self.observed)
        date, cutoff = _stamp(close)
        if day != date or seen is None or cutoff is None or seen > cutoff:
            raise ValueError("use quotes from the same UTC day observed by the close")
        if (not low <= self.sessions <= high or min(self.variance, self.atm) <= 0
                or any(isinstance(v, bool) or not math.isfinite(v)
                       for v in (self.variance, self.atm, self.skew))):
            raise ValueError("check option tenor, total variances and skew")
        return math.sqrt(self.variance) * math.sqrt(self.atm) / self.sessions


@dataclass(frozen=True)
class History:
    """Completed standardized market losses and paired residual variance ratios."""
    known: str
    losses: np.ndarray
    residual: np.ndarray
    multiplier: float

    def states(self, close):
        _, stamp = _stamp(self.known)
        x, v = np.asarray(self.losses, float), np.asarray(self.residual, float)
        if stamp is None or stamp > _stamp(close)[1]:
            raise ValueError("history must be available by the forecast close")
        # Each outer 0.1% bin needs at least two observations for its variance.
        if (x.ndim != 1 or len(x) < 2000 or x.shape != v.shape or not np.isfinite(x).all()
                or not np.isfinite(v).all() or v.min() <= 0 or not 0 < self.multiplier < math.inf):
            raise ValueError("give a positive multiplier and at least 2000 paired observations")
        x = (x - x.mean()) * math.sqrt(self.multiplier)
        v = v / v.mean()
        edges = np.array([.001, .002, .005, .01, .02, .05, .1, .2, .35, .5])
        cuts = np.rint(len(x) * np.r_[edges, 1 - edges[-2::-1]]).astype(int)
        bins = np.split(x.argsort(), cuts)
        states = np.array([(len(i)/len(x), x[i].mean(), x[i].var(), v[i].mean()) for i in bins]).T
        if np.any(states[2] <= 0):
            raise ValueError("market losses must vary within each historical bin")
        return states


def _survival(x):
    return stdtr(7, -x * math.sqrt(7/5))


@dataclass(frozen=True)
class _Loss:
    mass: np.ndarray
    mean: np.ndarray
    scale: np.ndarray

    def probability(self, threshold):
        if not math.isfinite(threshold):
            raise ValueError("give a finite loss threshold")
        return float(self.mass @ _survival((threshold - self.mean) / self.scale))

    def threshold(self, p):
        """Loss exceeded with probability p, including thresholds below the median."""
        if not 0 < p < 1:
            raise ValueError("give an exceedance probability in (0, 1)")
        if p > .5:
            return -_Loss(self.mass, -self.mean, self.scale).threshold(1-p)
        bounds = self.mean - self.scale * stdtrit(7, p) * math.sqrt(5/7)
        lo, hi = bounds.min(), bounds.max()
        # The mixture quantile lies between the component quantiles.
        if lo == hi or self.probability(lo) <= p:
            return float(lo)
        if self.probability(hi) >= p:
            return float(hi)
        return brentq(lambda y: self.probability(y) - p, lo, hi, xtol=np.finfo(float).tiny)

    def tail(self, confidence):
        if not .90 <= confidence < 1:
            raise ValueError("give a confidence in [0.9, 1)")
        p = 1 - confidence
        q = self.threshold(p)
        x = (q - self.mean) / self.scale
        # Integral of z times the unit-variance t(7) density above x.
        partial = 8 / (3 * math.pi * math.sqrt(5)) * (1 + x*x/5)**-3
        es = self.mass @ (self.mean * _survival(x) + self.scale * partial) / p
        return float(q), float(es)


def _both(x, y, rho):
    """Joint t(7) survival by conditioning on the first variate, z = sqrt(5) tan(u)."""
    if rho >= 1 - 1e-14:
        return _survival(max(x, y))
    if rho <= -1 + 1e-14:
        return max(0., _survival(x) - _survival(-y))
    k = math.sqrt(8 / (1 - rho*rho))
    a = y / math.sqrt(5)

    def density(u):
        c = math.cos(u)
        return 16 / (5 * math.pi) * c**6 * stdtr(8, k * (rho * math.sin(u) - a*c))

    split = [math.atan(a/rho)] if rho else [0.]
    return quad(density, math.atan(x / math.sqrt(5)), math.pi/2, points=split, epsabs=1e-12)[0]


@dataclass(frozen=True)
class _Model:
    securities: tuple
    mass: np.ndarray
    mean: np.ndarray
    common: np.ndarray
    loading: np.ndarray
    residual: np.ndarray
    scale: np.ndarray

    def _book(self, weights):
        if (not weights or weights.keys() - set(self.securities)
                or any(isinstance(v, bool) or not math.isfinite(v) for v in weights.values())):
            raise ValueError("give finite weights on covered securities")
        w = np.array([weights.get(name, 0.) for name in self.securities])
        exposure = w @ self.loading
        adjusted = self.scale * w
        variance = self.common * exposure**2 + ((adjusted @ self.residual) * adjusted).sum(1)
        if not (np.isfinite(variance) & (variance > 0)).all():
            raise ValueError("book must have positive variance in each state")
        return _Loss(self.mass, self.mean * exposure, np.sqrt(variance)), exposure, adjusted

    def loss(self, weights):
        return self._book(weights)[0]

    def joint_probability(self, left, x, right, y):
        """Probability of losses above x and y respectively, on the same horizon."""
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("give finite loss thresholds")
        a, u, s = self._book(left)
        b, v, t = self._book(right)
        cov = self.common * u * v + ((s @ self.residual) * t).sum(1)
        pairs = zip((x-a.mean)/a.scale, (y-b.mean)/b.scale, cov/(a.scale*b.scale))
        return float(self.mass @ [_both(*args) for args in pairs])


def option_risk(daily, monthly, horizon, benchmark, front, back=None, *, stocks=None, history=None):
    """Research forecast. Use unadjusted Stated forecasts and a long-only index proxy."""
    stocks = {} if stocks is None else stocks
    names = daily.securities
    if (isinstance(horizon, bool) or daily.horizon != 1 or monthly.horizon != 21 or horizon not in (1, 21)
            or daily.close != monthly.close or names != monthly.securities or len(set(names)) != len(names)
            or daily.diagnostics.get("convention") != monthly.diagnostics.get("convention")
            or any("options" in f.settings for f in (daily, monthly))):
        raise ValueError("use matching 1 and 21 session forecasts without the options overlay")
    if ((benchmark.keys() | stocks.keys()) - set(names) or any(
            isinstance(v, bool) or v < 0 for v in benchmark.values())
            or not math.isclose(sum(benchmark.values()), 1.)):
        raise ValueError("use covered names and nonnegative benchmark weights summing to one")
    if front is None or (horizon == 21 and back is None):
        raise ValueError("supply the front strip and, for 21 sessions, the back strip")
    if horizon == 1 and history is not None:
        raise ValueError("use historical monthly shocks only for 21 sessions")
    close = daily.close
    near = front.rate(close, 3, 10)
    far = back.rate(close, 15, 24) if back is not None else None
    weights = np.array([benchmark.get(s, 0.) for s in names])
    matrices = [f.covariance() for f in (daily, monthly)]
    market = np.array([weights @ c @ weights for c in matrices])
    if not (market > 0).all() or not all((c.diagonal() > 0).all() for c in matrices):
        raise ValueError("expected positive market and stock variances")
    j = int(horizon == 21)
    cov = matrices[j]
    loading = cov @ weights / math.sqrt(market[j])
    residual = cov - np.outer(loading, loading)
    share = np.clip(loading**2 / cov.diagonal(), 0, 1)
    strip = back if j else front
    gain = math.sqrt(np.clip(.85 * (far if j else near) * horizon / market[j], .25, 4.))
    wing = np.clip(math.log(strip.variance) - math.log(strip.atm), 0., .5)
    sigma = math.sqrt((.60 if j else .35)**2 / 2 + 2*wing)
    eta = np.clip(.5 * strip.skew / sigma, -.6, .6)
    own = np.ones(len(names))
    vol = np.full(len(names), .5 * sigma)
    for i, name in enumerate(names):
        if name not in stocks:
            continue
        q = stocks[name]
        rate = q.rate(close, 3, 11)
        vol[i] = np.clip(.5 * (sigma + q.skew), 0., 1.25)
        if far is None:
            continue
        # Remove the benchmark update for the stock's tenor before adjusting residual risk.
        f = (q.sessions - 1) / 20
        native = (1-f)*matrices[0][i, i] + f*matrices[1][i, i]/21
        base = (1-f)*market[0] + f*market[1]/21
        t = np.clip((q.sessions-front.sessions)/(back.sessions-front.sessions), 0, 1)
        matched = .85 * ((1-t)*near + t*far)
        shift = math.sqrt(np.clip(matched/base, .25, 4)) - 1
        gap = (rate/native - 1 - share[i]*shift) / max(1-share[i], .25)
        own[i] += .5 * min(1., q.sessions/horizon) * np.clip(gap, -.75, 3.)
    z, mass = np.polynomial.hermite_e.hermegauss(15)
    mass /= mass.sum()
    mean = math.sqrt(gain) * eta * z
    common = gain * (1 - eta**2) * np.exp(sigma*z - .5*sigma**2)
    scale = np.sqrt(own) * np.exp(.5*z[:, None]*vol - .25*vol**2)
    if history is not None:
        p, m, v, r = history.states(close)
        mass = .5 * np.r_[mass, p]
        mean, common = np.r_[mean, m], np.r_[common, v]
        scale = np.vstack([scale, np.sqrt(r[:, None]*own)])
    return _Model(names, mass, mean, common, loading, residual, scale)
