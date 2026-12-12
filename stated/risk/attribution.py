"""Condition the prior covariance forecast on subsequently observed returns."""

from itertools import combinations
import math

import numpy as np


BLOCKS = ("market", "industry", "style", "peers", "unnamed")


def explain(forecast, returns):
    """Reconcile the one-session outcome and prior variance for each observed security."""
    if forecast.horizon != 1:
        raise ValueError("use the preceding one-session forecast")
    names = forecast.securities
    if set(returns) - set(names):
        raise ValueError("a return names a security outside the forecast")
    seen = [i for i, name in enumerate(names) if returns.get(name) is not None]
    if not seen:
        raise ValueError("no matching returns")
    values = [returns[names[i]] for i in seen]
    if any(isinstance(value, bool) or not math.isfinite(value) for value in values):
        raise ValueError("expected finite returns")
    if forecast.peer_blocks or forecast.settings.get("attribution") == "other_issuers":
        return _other_issuers(forecast, returns)
    if not set(forecast.blocks) <= set(BLOCKS):
        raise ValueError("unknown attribution block")
    y = np.array(values)
    X = forecast.exposures[seen]
    F = forecast.factor_covariance
    d = forecast.specific_variance[seen]
    # Posterior mean of the factor move. The smaller solve is in factor space.
    weighted = X.T / d
    move = np.linalg.solve(np.eye(len(F)) + F @ weighted @ X, F @ weighted @ y)
    columns = {block: np.flatnonzero(np.asarray(forecast.blocks) == block) for block in BLOCKS}
    amounts = {block: X[:, idx] @ move[idx] for block, idx in columns.items()}
    amounts["own"] = y - X @ move

    def covariance(left, right):
        a, b = columns[left], columns[right]
        return np.einsum("ik,kl,il->i", X[:, a], F[np.ix_(a, b)], X[:, b])

    variances = {block: covariance(block, block) for block in BLOCKS} | {"own": d}
    cross = {a + "/" + b: 2 * covariance(a, b) for a, b in combinations(BLOCKS, 2)}
    total = np.einsum("ik,kl,il->i", X, F, X) + d
    if (not np.allclose(sum(amounts.values()), y, atol=1e-12, rtol=1e-10)
            or not np.allclose(sum(variances.values()) + sum(cross.values()), total, atol=1e-12, rtol=1e-10)):
        raise ValueError("attribution does not reconcile")
    return {names[i]: {"return": float(y[j]), "forecast_variance": float(total[j]),
                       "contributions": {key: float(values[j]) for key, values in amounts.items()},
                       "variances": {key: float(values[j]) for key, values in variances.items()},
                       "cross_terms": {key: float(values[j]) for key, values in cross.items()}}
            for j, i in enumerate(seen)}


def _other_issuers(forecast, returns):
    """Condition on all other issuers. Sum of covariances is the reconciliation adjustment."""
    from .split import PIECES, split

    codes = {"tail": "style", "line": "industry", "customer": "industry", "group": "industry"}
    pieces = np.array([PIECES.index(codes.get(block, block)) for block in forecast.blocks])
    y = np.array([np.nan if returns.get(s) is None else returns[s] for s in forecast.securities])
    sigma = forecast.sigma()
    parts = split(sigma, y, pieces, forecast.diagnostics.get("issuers"))
    total = sigma.stock_var()
    if not np.allclose(parts.value[parts.ok].sum(axis=1), y[parts.ok], atol=1e-12, rtol=1e-10):
        raise ValueError("attribution does not reconcile")
    return {forecast.securities[i]: {
        "return": float(y[i]), "forecast_variance": float(total[i]),
        "contributions": dict(zip(PIECES, parts.value[i].tolist())),
        "variances": dict(zip(PIECES, parts.var[i].tolist())),
        "cross_terms": {"all pairs": float(total[i] - parts.var[i].sum())},
    } for i in np.flatnonzero(parts.ok)}
