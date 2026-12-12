"""The scorecard's statistics (spec, "Scorecard").

All of them take arrays shaped (dates, portfolios) of forecast variance and
realized return, with NaN where a portfolio did not exist on a date.
"""

from __future__ import annotations

import numpy as np


def _observations(fvar, ret):
    variance = np.asarray(fvar, dtype=float)
    returns = np.asarray(ret, dtype=float)
    if variance.ndim != 2 or variance.shape != returns.shape:
        raise ValueError("variance and return arrays must have matching date and portfolio dimensions")
    valid = np.isfinite(variance) & (variance > 0) & np.isfinite(returns)
    return np.where(valid, variance, np.nan), np.where(valid, returns, np.nan)


def _mean(values):
    finite = values[np.isfinite(values)]
    return float(finite.mean()) if finite.size else np.nan


def qlike(fvar: np.ndarray, ret: np.ndarray) -> np.ndarray:
    """Forecast loss per cell: log(forecast variance) + realized squared return / forecast variance."""
    variance, returns = _observations(fvar, ret)
    with np.errstate(over="ignore"):
        loss = np.log(variance) + returns * returns / variance
    return np.where(np.isfinite(loss), loss, np.nan)


def daily_mean(x: np.ndarray, min_count: int = 1) -> np.ndarray:
    """Mean across portfolios on each date, NaN on dates with too few portfolios."""
    n = np.isfinite(x).sum(axis=1)
    out = np.where(np.isfinite(x), x, 0.0).sum(axis=1) / np.maximum(n, 1)
    return np.where(n >= min_count, out, np.nan)


def newey_west_se(d: np.ndarray, lags: int | None = None) -> float:
    """Standard error of the mean of a serially correlated series."""
    if lags is not None and (type(lags) is not int or lags < 0):
        raise ValueError("lags must be a nonnegative integer")
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 10 or (lags is not None and lags >= n):
        return np.nan
    if lags is None:
        lags = int(np.floor(4 * (n / 100.0) ** (2.0 / 9.0)))
    e = d - d.mean()
    s = float(e @ e) / n
    for k in range(1, lags + 1):
        s += 2.0 * (1.0 - k / (lags + 1.0)) * float(e[k:] @ e[:-k]) / n
    return float(np.sqrt(max(s, 0.0) / n))


def diebold_mariano(loss_a: np.ndarray, loss_b: np.ndarray, lags: int | None = None) -> dict:
    """Compare two models on one family. Negative means model A has the lower loss.

    The loss difference is averaged across portfolios each day and the test is
    run on that daily series, because portfolios in one family share their days.
    """
    if loss_a.ndim != 2 or loss_a.shape != loss_b.shape:
        raise ValueError("paired losses must have matching date and portfolio dimensions")
    both = np.isfinite(loss_a) & np.isfinite(loss_b)
    difference = np.full(loss_a.shape, np.nan)
    np.subtract(loss_a, loss_b, where=both, out=difference)
    d = daily_mean(difference)
    se = newey_west_se(d, lags)
    mean = _mean(d)
    return {"mean_diff": mean, "se": se, "dm": mean / se if se > 0 else np.nan,
            "days": int(np.isfinite(d).sum()), "paired": int(both.sum())}


def calibration(fvar: np.ndarray, ret: np.ndarray, min_obs: int = 60) -> np.ndarray:
    """Per portfolio: root mean square of realized return over forecast volatility. Target 1.

    The mean of a standardized return is not removed. A forecast is of the second
    moment around zero, and removing the mean would flatter a portfolio that drifted.
    """
    fvar, ret = _observations(fvar, ret)
    with np.errstate(over="ignore"):
        z2 = ret * ret / fvar
    z2 = np.where(np.isfinite(z2), z2, np.nan)
    n = np.isfinite(z2).sum(axis=0)
    out = np.sqrt(np.nansum(z2, axis=0) / np.where(n > 0, n, 1))
    return np.where(n >= min_obs, out, np.nan)


def family_summary(fvar: np.ndarray, ret: np.ndarray, min_obs: int = 60) -> dict:
    """The numbers reported for one family and one model."""
    loss = qlike(fvar, ret)
    b = calibration(fvar, ret, min_obs)
    b = b[np.isfinite(b)]
    fvar, ret = _observations(fvar, ret)
    with np.errstate(over="ignore"):
        z2 = ret * ret / fvar
    by_day = daily_mean(z2)
    return {
        "loss": _mean(daily_mean(loss)),
        "scored": int(np.isfinite(loss).sum()),
        "excluded": int(loss.size - np.isfinite(loss).sum()),
        "calibration_median": float(np.median(b)) if len(b) else np.nan,
        "calibration_p10": float(np.percentile(b, 10)) if len(b) else np.nan,
        "calibration_p90": float(np.percentile(b, 90)) if len(b) else np.nan,
        "calibration_abs_error": float(np.mean(np.abs(b - 1.0))) if len(b) else np.nan,
        "calibration_pooled": float(np.sqrt(_mean(by_day))),
        "portfolios": int(len(b)),
        "days": int(np.isfinite(by_day).sum()),
    }


def leftover_correlation(e: np.ndarray, min_obs: int = 200) -> dict:
    """Mean absolute pairwise correlation of standardized specific returns over one window.

    `e` is (days, stocks) with NaN where a stock was absent. Only stocks present on
    at least `min_obs` days are used, and each pair is measured on its common days.
    """
    keep = np.isfinite(e).sum(axis=0) >= min_obs
    x = e[:, keep]
    if x.shape[1] < 2:
        return {"mean_abs_corr": np.nan, "benchmark": np.nan, "stocks": int(keep.sum())}
    ok = np.isfinite(x)
    z = np.where(ok, x, 0.0)
    okf = ok.astype(float)
    n = okf.T @ okf
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_i = (z.T @ okf) / n  # mean of stock i over the days it shares with stock j
        cov = (z.T @ z) / n - mean_i * mean_i.T
        var_i = ((z * z).T @ okf) / n - mean_i * mean_i
        corr = cov / np.sqrt(var_i * var_i.T)
    iu = np.triu_indices_from(corr, k=1)
    c, m = corr[iu], n[iu]
    good = np.isfinite(c) & (m >= min_obs)
    return {
        "mean_abs_corr": _mean(np.abs(c[good])),
        "benchmark": _mean(np.sqrt(2.0 / (np.pi * m[good]))),
        "stocks": int(keep.sum()),
    }
