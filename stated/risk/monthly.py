"""A 21-session scale and asymmetry prior from the market component of book risk."""

from dataclasses import replace
import math

import numpy as np


def market_covariances(forecast):
    """Covariance of every position with the equal-weight universe, including peers."""
    x, d = forecast.exposures, forecast.specific_variance
    own = d.astype(float, copy=True)
    for rows, correlation in forecast.peer_blocks:
        sd = np.sqrt(d[rows])
        own[rows] = sd * (correlation @ sd)
    return x @ (forecast.factor_covariance @ x.mean(axis=0)) + own / len(d)


def variance_multipliers(loss, native):
    """Project asymmetric market variance, then adjust common and residual risk separately."""
    n = len(loss)
    projected = np.full(n, np.nan)
    level = fast = 0.
    seen = 0
    # E[Z² 1{Z>0}] = 1/2 under the symmetric daily innovation prior.
    persistence = .9025 + .04 + .09 / 2
    duration = (1 - persistence**21) / (1 - persistence)
    for i, r in enumerate(loss):
        if not np.isfinite(r):
            fast = persistence * fast + (1 - persistence) * level
            continue
        seen += 1
        level += (r*r - level) / min(seen, 504)
        fast = .0125 * level + .9025 * fast + (.04 + .09 * (r > 0)) * r*r
        if seen >= 126 and level > 0:
            projected[i] = duration * fast + (21 - duration) * level

    kernel = np.ones(min(504, n))
    count = np.convolve(np.isfinite(loss), kernel)[:n]
    energy = np.convolve(np.nan_to_num(loss)**2, kernel)[:n]
    slow = np.divide(21 * energy, count, out=np.full(n, np.nan), where=(count >= 126) & (energy > 0))
    # Retain half the native forecast, including any event and option inputs.
    valid = np.isfinite(native) & (native > 0)
    relative = np.divide(projected, native, out=np.full(n, np.nan), where=valid)
    blend = .5 * (1 + np.clip(relative, .25, 4.))
    state = np.clip(np.sqrt(blend * native / slow), .5, 2.)
    return blend * np.exp(.19) * state**(-.27), np.exp(.07) * state**(-.23)


def adjust_monthly(base, covariance, market, multipliers):
    """Pool with the direct fit before issuing ranks for conditional calibration."""
    common, residual = multipliers
    for t, f in enumerate(base):
        if f is None or not f.fitted or not math.isfinite(common[t]) or not math.isfinite(covariance[t]):
            yield f
            continue
        rho = float(np.clip(covariance[t] / math.sqrt(f.variance * market[t]), -1., 1.))
        # Only the projected component receives the market volatility shock.
        ratio = rho**2 * common[t] + (1 - rho**2) * residual[t]
        r = rho * math.sqrt(common[t] / ratio)
        skew = r * (.08 + .23 * r*r)
        weight = 1260 / (1260 + f.observations)
        scale = f.scale * (math.sqrt(f.variance * ratio) / f.scale)**weight
        yield replace(f, scale=scale, skew=weight * skew + (1 - weight) * f.skew,
                      market_correlation=rho, monthly_weight=weight)
