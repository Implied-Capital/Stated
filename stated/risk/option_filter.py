"""Sequential conversion of option summaries to physical 21-session risk signals."""

from dataclasses import dataclass, field
import math

import numpy as np

from ..features.imported import _stamp
from .option_tails import Strip


@dataclass(frozen=True)
class Quote:
    strip: Strip
    spread: float  # (ask - bid) / midpoint for the variance strip
    wings: bool = True

    def weight(self):
        if not 0 <= self.spread < 2:
            raise ValueError("expected a relative bid/ask spread in [0, 2)")
        # Reliability falls with relative pricing error.
        return 1 / (1 + (self.spread / .25)**2)


@dataclass(frozen=True)
class Adjustment:
    close: str
    market: float = 1.
    tilt: float = 0.
    stocks: dict = field(default_factory=dict)
    observations: int = 0
    slope: float = 0.


def _features(front, back, close, variance):
    near = front.strip.rate(close, 3, 10)
    far = back.strip.rate(close, 15, 24)
    wing = math.log(back.strip.variance / back.strip.atm)
    # The variance fit excludes the put/call spread. Measure tilt separately.
    x = np.array([1., math.log(21*far/variance), math.log(near/far),
                  math.log(variance/.0021), wing])
    return np.clip(x, -2, 2), min(front.weight(), back.weight())


def _index(rows, x, quote, reliability):
    # Regularize toward equal log weights on native and options. Each completed
    # overlapping window contributes 1/21 as much as a nonoverlapping month.
    prior = np.array([0., .5, 0., 0., 0.])
    penalty = np.array([12., 24., 24., 48., 48.])
    beta = prior.copy()
    slope = tilt = 0.
    if rows:
        data = np.asarray(rows)
        design = data[:, :5]
        weights, ratio, imbalance, skew = data[:, 5:].T
        weights = weights / 21
        # Newton iterations for penalized QLIKE with a log link.
        for _ in range(10):
            expected = ratio * np.exp(-design @ beta)
            grad = design.T @ (weights * (1 - expected)) + penalty * (beta - prior)
            hess = (design.T * (weights * expected)) @ design + np.diag(penalty)
            step = np.linalg.solve(hess, grad)
            beta -= step
            if max(abs(step)) < 1e-9:
                break
        ok = np.isfinite(skew)
        if ok.any() and quote.wings:
            # Learn signed semivariance imbalance, controlling for the same
            # volatility information. Only the surprise in put richness can
            # change asymmetry. Shrink toward a small positive transmission.
            w = weights[ok]
            center = np.average(skew[ok], weights=w)
            z = np.column_stack([design[ok], skew[ok] - center])
            precision = np.diag([0., 12., 12., 12., 12., 2.])
            rhs = z.T @ (w * imbalance[ok]) + precision[:, -1] * .15
            fit = np.linalg.solve((z.T * w) @ z + precision, rhs)
            slope = float(np.clip(fit[-1], 0., .5))
            trust = w.sum() / (w.sum() + 12)
            tilt = np.clip(trust * reliability * slope * (quote.strip.skew-center), -.10, .10)
    return math.exp(np.clip(reliability * (x @ beta), -math.log(2), math.log(2))), float(tilt), slope


class OptionFilter:
    """Call once per trading close, including closes with no quotes or missing returns."""

    def __init__(self):
        self._days = []
        self._index = []
        self._own = {}
        self._pool = np.zeros(2)

    def update(self, close, index_return, variance, *, front=None, back=None,
               stocks=None, returns=None, daily=None, monthly=None):
        """Returns end today. Variances start today. Mappings use stable listing IDs."""
        date, stamp = _stamp(close)
        if stamp is None or (self._days and date <= self._days[-1][0]):
            raise ValueError("give increasing trading closes on distinct UTC days")
        if index_return is not None and not math.isfinite(index_return):
            raise ValueError("give a finite index return or None")
        if not 0 < variance < math.inf:
            raise ValueError("give positive projected index variance")
        if (front is None) != (back is None):
            raise ValueError("supply both index tenors or neither")
        features = None
        if front is not None:
            x, quality = _features(front, back, close, variance)
            features = (x, quality, variance, back.strip.skew if back.wings else np.nan)
        realized = {} if returns is None else dict(returns)
        if any(v is not None and not math.isfinite(v) for v in realized.values()):
            raise ValueError("give finite stock returns or None")
        readings = {}
        for name, quote in (stocks or {}).items():
            q = quote.strip
            rate = q.rate(close, 3, 11)
            if not (daily and monthly and 0 < daily.get(name, 0) < math.inf
                    and 0 < monthly.get(name, 0) < math.inf):
                raise ValueError("supply both stock variances for quoted names")
            n = round(q.sessions)
            f = (q.sessions-1)/20
            base = (1-f)*daily[name] + f*monthly[name]/21
            readings[name] = n, rate, quote.weight(), base

        # Settle pending windows before forecasting. Missing outcomes never
        # enter calibration. New instruments cannot inherit another ID's history.
        self._days.append((date, index_return, realized, features, readings))
        if len(self._days) == 22:
            old = self._days.pop(0)[3]
            y = np.array([r[1] for r in self._days], float)
            if old and np.isfinite(y).all() and y @ y > 0:
                a, weight, base, skew = old
                energy = y @ y
                self._index.append([*a, weight, energy/base, -(y @ abs(y))/energy, skew])
        for n in range(3, min(len(self._days), 12)):
            for name, (tenor, rate, weight, _) in self._days[-n-1][4].items():
                if n != tenor:
                    continue
                y = [r[2].get(name) for r in self._days[-n:]]
                if None not in y:
                    increment = weight/n * np.array([min(10., np.dot(y, y)/(n*rate)), 1.])
                    own = self._own.setdefault(name, np.zeros(2))
                    own += increment
                    self._pool += increment

        market, tilt, slope = (1., 0., 0.) if features is None else _index(
            self._index, x, back, quality)
        pool = (self._pool[0]+52)/(self._pool[1]+52)
        own = {}
        for name, (n, rate, weight, base) in readings.items():
            total, count = self._own.get(name, (0., 0.))
            physical = rate * (total + 26*pool)/(count + 26)
            own[name] = (weight*n/21, float(np.clip(physical/base, .25, 4.)))
        return Adjustment(close, market, tilt, own, len(self._index), slope)
