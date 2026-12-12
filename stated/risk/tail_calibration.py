"""Conditional calibration of the exceedance probabilities of issued forecasts."""

from dataclasses import replace

import numpy as np
from scipy.special import ndtri


# Bins of the original survival probability, worst losses first. Score each
# interval by its mean normal score and second and third Hermite polynomials.
EDGES = np.array([0., .005, .025, .10, .25, .5, .75, .90, .975, .995, 1.])
_WIDTH = np.diff(EDGES)
_z = -ndtri(EDGES[1:-1])
_pdf = np.exp(-.5 * _z**2) / np.sqrt(2 * np.pi)
_SCORES = np.column_stack([np.diff(np.r_[0., _pdf * v, 0.]) / _WIDTH
                           for v in (1., _z / np.sqrt(2), (_z**2 - 1) / np.sqrt(6))])


def _mass(x, beta):
    logits = (x @ beta) @ _SCORES.T
    density = _WIDTH * np.exp(logits - logits.max(axis=-1, keepdims=True))
    return density / density.sum(axis=-1, keepdims=True)


def _estimate(x, ranks, horizon):
    """Regularized multinomial likelihood. The prior is an unchanged forecast."""
    observed = _SCORES[np.searchsorted(EDGES[1:-1], ranks)]
    beta = np.zeros((x.shape[1], 3))
    precision = np.broadcast_to([14., 24., 32.], beta.shape).copy()
    precision[0] = [32., 12., 20.]
    precision = precision**2 * horizon
    for _ in range(50):
        prob = _mass(x, beta)
        mean = prob @ _SCORES
        gradient = x.T @ (observed - mean) - precision * beta
        information = np.diag(precision.ravel())
        for j in range(3):
            for k in range(j+1):
                weight = prob @ (_SCORES[:, j] * _SCORES[:, k]) - mean[:, j] * mean[:, k]
                block = x.T @ (weight[:, None] * x)
                information[j::3, k::3] += block
                if j != k:
                    information[k::3, j::3] += block
        step = np.linalg.solve(information, gradient.ravel()).reshape(beta.shape)
        # Saturated bins can otherwise send Newton iterations from one
        # extreme to the other. Limit the change in each training logit.
        maximum = np.abs((x @ step) @ _SCORES.T).max()
        beta += step / max(1., maximum/2)
        if np.abs(step).max() < 1e-7:
            return beta
    raise ValueError("tail calibration did not converge")


def market_signals(market, friday):
    """Positive for aggregate losses, scaled only with observations through the close."""
    kernel = np.ones(126)
    count = np.convolve(np.isfinite(market), kernel)[:len(market)]
    energy = np.convolve(np.nan_to_num(market)**2, kernel)[:len(market)]
    scaled = np.divide(market * np.sqrt(count), np.sqrt(energy), out=np.zeros_like(market),
                       where=(count >= 63) & (energy > 0) & np.isfinite(market))
    return np.clip(scaled, -3., 3.), np.asarray(friday, float) - .2


def _weight(advantage, horizon):
    """Mix with the reference by past censored log score, with a Beta(1.5, 2.5) prior."""
    discount = .5 ** (np.arange(len(advantage)-1, -1, -1)/756) / horizon
    lo, hi = 0., 1.
    for _ in range(24):
        w = (lo + hi)/2
        slope = .5/w - 1.5/(1-w) + discount @ (advantage / (1+w*advantage))
        if slope > 0:
            lo = w
        else:
            hi = w
    return (lo + hi)/2


def calibrate(base, loss, daily, market, horizon):
    """Learn from base forecasts as issued. Never recompute past ranks with today's fit."""
    n = len(loss)
    own = np.zeros(n)
    own[1:] = np.clip(np.nan_to_num(loss[1:] / daily[:-1]), -3., 3.)
    broad, friday = market
    columns = [np.ones(n), own, broad]
    for length in (5, 21):
        kernel = np.ones(length) / np.sqrt(length)
        for signal in (own, broad):
            columns.append(np.clip(np.convolve(signal, kernel)[:n], -3., 3.))
    columns += [np.abs(own)-.75, np.abs(broad)-.75]
    if horizon == 1:
        columns.append(friday)
    x = np.column_stack(columns)
    ranks = np.full(n, np.nan)
    issued = np.tile(_WIDTH, (n, 1))
    advantage = np.zeros(n)
    beta = None
    for t, forecast in enumerate(base):
        i = t-horizon
        if i >= 0 and base[i] is not None and base[i].fitted:
            realized = loss[i+1:t+1].sum()
            if np.isfinite(realized):
                p = ranks[i] = base[i].probability(realized)
                # Censor the middle 80%. Both tails matter for signed books.
                if .1 < p < .9:
                    advantage[i] = issued[i, 3:-3].sum()/.8 - 1
                else:
                    j = np.searchsorted(EDGES[1:-1], p)
                    advantage[i] = issued[i, j]/_WIDTH[j] - 1
        if t % 21 == 0:
            weight = _weight(advantage[max(0, i+1-3780):max(i+1, 0)], horizon)
        if t % 126 == 0:
            start = max(0, i+1-3780)
            subset = slice(start, max(i+1, 0))
            ok = np.isfinite(ranks[subset])
            count = int(ok.sum())
            beta = _estimate(x[subset][ok], ranks[subset][ok], horizon) if count >= 504 else None
        if beta is None or forecast is None or not forecast.fitted:
            yield forecast
        else:
            issued[t] = _mass(x[t], beta)
            mixture = _WIDTH + weight * (issued[t] - _WIDTH)
            yield replace(forecast, mass=tuple(map(float, mixture)), calibrated=count, calibration_weight=weight)
