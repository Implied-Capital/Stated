"""Conditional loss distributions for fixed portfolios, in fractional return units."""

from dataclasses import asdict, dataclass
import math

import numpy as np
from scipy.optimize import minimize
from scipy.special import digamma, gammaln, stdtr, stdtrit

from ..features.imported import _stamp
from .monthly import adjust_monthly, market_covariances, variance_multipliers
from .scoring import _market_losses, _variance
from .tail_calibration import EDGES, calibrate, market_signals


def _constants(df, skew):
    # Hansen (1994). Center and standardize the two halves of a split Student t.
    log_c = gammaln((df + 1) / 2) - gammaln(df / 2) - np.log(np.pi * (df - 2)) / 2
    a = 4 * skew * np.exp(log_c) * (df - 2) / (df - 1)
    return log_c, a, np.sqrt(1 + 3 * skew**2 - a**2)


@dataclass(frozen=True)
class Loss:
    """A skew-t reference law with optional conditional masses for its probability bins."""

    variance: float
    scale: float
    df: float
    skew: float
    observations: int
    fitted: bool = True
    mass: tuple = ()
    calibrated: int = 0
    calibration_weight: float = 0.
    market_correlation: float | None = None
    monthly_weight: float = 0.

    def __post_init__(self):
        if (not all(map(math.isfinite, (self.variance, self.scale, self.df, self.skew)))
                or min(self.variance, self.scale) <= 0 or self.df <= 2 or abs(self.skew) > .7):
            raise ValueError("invalid skew-t parameters")

        if self.mass and (len(self.mass) != len(EDGES)-1 or not math.isclose(sum(self.mass), 1., rel_tol=1e-12)
                          or min(self.mass) <= 0):
            raise ValueError("expected positive bin masses summing to one")

    def export(self):
        probabilities = {str(n): self.probability(n / 100) for n in (1, 2, 3, 5, 10, 20)}
        return asdict(self) | {"rank_edges": EDGES.tolist() if self.mass else [],
                               "var_es": {str(c): self.tail(c / 100) for c in (95, 99)},
                               "above_5pct": probabilities["5"], "loss_probabilities": probabilities}

    def probability(self, threshold):
        """Probability of losing more than threshold."""
        if not math.isfinite(threshold):
            raise ValueError("give a finite loss threshold")
        _, a, b = _constants(self.df, self.skew)
        x = b * threshold / self.scale + a
        side = 1 + self.skew if x >= 0 else 1 - self.skew
        t = x / side * math.sqrt(self.df / (self.df - 2))
        p = float(side * stdtr(self.df, -t) if x >= 0 else 1 - side * stdtr(self.df, t))
        if not self.mass:
            return p
        return float(np.interp(p, EDGES, [0., *np.cumsum(self.mass)[:-1], 1.]))

    def tail(self, confidence):
        """One-sided VaR and expected shortfall at a confidence of 90% or higher."""
        if not .9 <= confidence < 1:
            raise ValueError("give a confidence in [0.9, 1)")
        df = self.df
        log_c, a, b = _constants(df, self.skew)

        def partial(p):
            # Quantile and unnormalized upper first moment. On the left
            # half use the complementary moment of the centered reference.
            sign = 1 if p <= (1 + self.skew)/2 else -1
            side = 1 + sign * self.skew
            size = p if sign == 1 else 1-p
            z = -stdtrit(df, size/side) * math.sqrt((df-2)/df)
            moment = math.exp(log_c) * (df-2)/(df-1) * (1 + z*z/(df-2)) ** ((1-df)/2)
            return self.scale * (sign*side*z-a)/b, self.scale * (side**2*moment-sign*a*size)/b

        mass = 1-confidence
        if not self.mass:
            q, m = partial(mass)
            return float(q), float(m/mass)
        total = previous = cumulative = 0.
        for i, weight in enumerate(self.mass):
            density = weight/(EDGES[i+1]-EDGES[i])
            stop = cumulative + weight >= mass
            p = EDGES[i] + (mass-cumulative)/density if stop else EDGES[i+1]
            q, m = partial(p)
            total += density * (m-previous)
            if stop:
                return float(q), float(total/mass)
            previous = m
            cumulative += weight
        raise ValueError("incomplete calibrated tail")


def _adjustment(x, beta):
    # Bound extrapolation after shocks outside the fit sample.
    return np.log(2.) * np.tanh((x @ beta) / np.log(2.))


def _fit(x, y, horizon):
    # Overlapping observations carry about one window's weight per horizon.
    # Regularize toward the unadjusted forecast and a symmetric t with six df.
    # Estimate shape about the sample center. Otherwise a persistent drift
    # can masquerade as asymmetry. The reference distribution has zero drift.
    y = y - y.mean()
    prior = np.zeros(x.shape[1] + 2)
    penalty = np.array([1., 5., 3.] + [12.] * (x.shape[1] - 1))

    def objective(p):
        df, skew = 2 + 4 * math.exp(p[0]), p[1]
        log_c, a, b = _constants(df, skew)
        log_scale = _adjustment(x, p[2:])
        u = b * y * np.exp(-log_scale) + a
        sign = np.sign(u)
        side = 1 + sign * skew
        z = u / side
        log_term = np.log1p(z*z / (df-2))
        nll = log_scale - math.log(b) - log_c + (df+1)/2 * log_term

        # Differentiate the split-t likelihood, including its normalization.
        dz = (df+1) * z / (df-2 + z*z)
        du = dz / side
        db = (du @ (u-a) - len(y)) / b
        da = du.sum() - db*a/b
        dc = .5 * (digamma((df+1)/2) - digamma(df/2) - 1/(df-2))
        ddf = da*a*(dc + 1/(df-2) - 1/(df-1)) - len(y)*dc + .5*(log_term.sum() - dz @ z/(df-2))
        dskew = da*4*math.exp(log_c)*(df-2)/(df-1) + db*3*skew/b - du @ (z*sign)
        beta = x.T @ ((1 - du*(u-a)) * (1 - (log_scale / np.log(2.))**2))
        grad = np.r_[ddf*(df-2), dskew, beta]
        return nll.sum()/horizon + .5 * np.sum((penalty*p)**2), grad/horizon + penalty**2*p

    fit = minimize(objective, prior, jac=True, method="L-BFGS-B",
                   bounds=[(-2, 3), (-.7, .7)] + [(-.5, .5)] * x.shape[1])
    if not fit.success:
        raise ValueError(f"tail fit failed: {fit.message}")
    return fit.x


def _features(loss, market, common, daily):
    """Current and trailing surprises relative to the preceding close's forecast."""
    z = np.ones_like(loss)
    z[1:] = np.nan_to_num(loss[1:] / daily[:-1], nan=1.)
    columns = [np.ones(len(loss))]
    # Express selloffs in local volatility units so a shock in a quiet market counts too.
    def rms(v):
        kernel = np.ones(126)
        count = np.convolve(np.isfinite(v), kernel)[:len(v)]
        total = np.convolve(np.nan_to_num(v)**2, kernel)[:len(v)]
        return np.sqrt(np.divide(total, count, out=np.full_like(total, np.nan), where=count >= 63))

    base = rms(market)
    stress = np.divide(market, base, out=np.zeros_like(loss), where=(base > 0) & np.isfinite(market))
    for window in (1, 5, 21, 126):
        # Use bounded state inputs. Keep uncapped observations in the likelihood.
        kernel = np.ones(window) / window
        def mean(v):
            return np.convolve(v, kernel)[:len(loss)]
        columns.append(np.log(.5 + mean(np.minimum(z*z, 16))*.5))
        if window <= 21:
            columns.append(mean(np.clip(stress, -3, 3)))
        if window == 5:
            columns.append(mean(common))
            columns.append(mean(common * np.clip(stress, 0, 3)))
    return np.column_stack(columns), rms(loss)


def _path(loss, features, vol, horizon):
    columns, rms = features
    relative = np.divide(rms * math.sqrt(horizon), vol, out=np.ones_like(vol), where=rms > 0)
    x = np.column_stack((columns, np.nan_to_num(np.log(np.clip(relative, .25, 4)))))
    windows = np.lib.stride_tricks.sliding_window_view(loss, horizon) if len(loss) >= horizon else None
    y = windows[1:].sum(axis=1) / vol[:-horizon] if windows is not None else np.empty(0)
    # Let persistent horizon miscalibration decay sooner than evidence about tail shape.
    # At t only update from windows ending by t. Gaps decay toward the original scale.
    multiplier = np.ones(len(vol))
    if horizon > 1:
        rate = 1 - .5**(1/504)
        for t, surprise in enumerate(y, horizon):
            prev = multiplier[t - 1]
            target = min(abs(surprise) * math.sqrt(math.pi/2), 4.) if np.isfinite(surprise) else 1.
            multiplier[t] = min(2., max(.5, prev + rate * (target - prev)))
        y = y / multiplier[:-horizon]
    params = None
    for t, sd in enumerate(vol):
        if t % 126 == 0:
            # For close t the last eligible forecast was issued at t - horizon.
            sample = slice(max(0, t-horizon+1-3780), max(0, t-horizon+1))
            ok = np.isfinite(y[sample])
            n = int(ok.sum())
            params = _fit(x[sample][ok], y[sample][ok], horizon) if n >= 252 and np.ptp(y[sample][ok]) > 0 else None
        if not np.isfinite(sd):
            yield None
        elif params is None:
            yield Loss(float(sd**2), float(sd), 6., 0., n, fitted=False)
        else:
            scale = sd * multiplier[t] * math.exp(_adjustment(x[t], params[2:]))
            yield Loss(float(sd**2), float(scale),
                       2 + 4 * math.exp(params[0]), float(params[1]), n)


def _book(returns, weights, variance, signals=None, monthly=None):
    legs = returns * weights
    loss = -legs.sum(axis=1)
    market = -(returns @ np.abs(weights)) / np.abs(weights).sum()
    # Off-diagonal contribution to squared P&L, retaining the signs of hedges.
    gross = np.abs(legs).sum(axis=1)
    common = np.divide(loss**2 - (legs**2).sum(axis=1), gross**2, where=gross > 0, out=np.zeros_like(loss))
    vol = np.sqrt(variance)
    x = _features(loss, market, common, vol[:, 0])
    paths = {h: list(_path(loss, x, vol[:, j], h)) for j, h in enumerate((1, 21))}
    if monthly is not None:
        paths[21] = list(adjust_monthly(paths[21], *monthly))
    if signals is None:
        return paths
    return {h: list(calibrate(base, loss, vol[:, 0], signals, h)) for h, base in paths.items()}


def portfolio_risk(forecasts, sessions, portfolios, *, monthly_dynamics=True):
    """Return book -> horizon -> Loss per close, or None when a position is uncovered."""
    return _portfolio_history(forecasts, sessions, portfolios, monthly_dynamics)[0]


def _portfolio_history(forecasts, sessions, portfolios, monthly_dynamics):
    """Share the final monthly inputs with joint forecasts in one pass over the stream."""
    if type(monthly_dynamics) is not bool:
        raise ValueError("monthly_dynamics must be a boolean")
    sessions = list(sessions)
    closes = [_stamp(s.close)[1] for s in sessions]
    if not closes or None in closes or any(a.date() >= b.date() for a, b in zip(closes, closes[1:])):
        raise ValueError("give increasing trading closes")
    convention = sessions[0].diagnostics.get("convention")
    if any(s.diagnostics.get("convention") != convention for s in sessions):
        raise ValueError("return convention changed")
    keys = [(t, h) for t in closes for h in (1, 21)]
    for book, weights in portfolios.items():
        if not weights or any(isinstance(w, bool) or not math.isfinite(w) or not w for w in weights.values()):
            raise ValueError(f"give finite nonzero position weights for {book}")
    variances = {book: np.full(len(keys), np.nan) for book in portfolios}
    market = np.full(len(sessions), np.nan)
    cross = {book: np.full(len(sessions), np.nan) for book in portfolios}
    for i, (f, key) in enumerate(zip(forecasts, keys, strict=True)):
        if (_stamp(f.close)[1], f.horizon) != key:
            raise ValueError("give both forecasts in order at each close")
        if set(f.securities) != set(sessions[i // 2].securities):
            raise ValueError("forecast and session membership differ")
        if f.diagnostics.get("convention") != convention:
            raise ValueError("return convention differs from forecast")
        pos = {s: j for j, s in enumerate(f.securities)}
        # The structural prior uses US industry data through 1999. Keep all
        # earlier forecasts and their subsequent calibration ranks direct.
        project = monthly_dynamics and f.horizon == 21 and len(pos) > 0 and closes[i // 2].year >= 2000
        if project:
            covariance = market_covariances(f)
            market[i // 2] = covariance.mean()
        for book, weights in portfolios.items():
            if weights.keys() <= pos.keys():
                v = _variance(f, pos, weights)
                if math.isfinite(v) and v > 0:
                    variances[book][i] = v
                    if project:
                        cross[book][i // 2] = sum(w * covariance[pos[name]] for name, w in weights.items())
    broad = _market_losses(sessions, closes)
    multipliers = variance_multipliers(broad, market) if monthly_dynamics else None
    signals = market_signals(broad, [t.weekday() == 4 for t in closes])
    result = {}
    for book, weights in portfolios.items():
        returns = np.full((len(sessions), len(weights)), np.nan)
        for i, session in enumerate(sessions):
            for j, name in enumerate(weights):
                if name in session.returns:
                    r, available = session.returns[name]
                    if r is not None and _stamp(available)[1] == closes[i]:
                        if isinstance(r, bool) or not math.isfinite(r):
                            raise ValueError(f"invalid return for {name}")
                        returns[i, j] = r
        monthly = (cross[book], market, multipliers) if monthly_dynamics else None
        result[book] = _book(returns, np.array(list(weights.values())), variances[book].reshape(-1, 2),
                            signals, monthly)
    return result, f, multipliers
