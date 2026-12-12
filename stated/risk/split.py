from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from riskmodel.model.engine import Sigma


PIECES = ("market", "industry", "style", "unnamed", "peers", "own")
MARKET, INDUSTRY, STYLE, UNNAMED, PEERS, OWN = range(6)


RISK = ("market", "industry", "style", "unnamed", "specific", "release", "after_move")


BLOCK_PIECE = {"market": MARKET, "industry": INDUSTRY, "line": INDUSTRY, "customer": INDUSTRY, "group": INDUSTRY,
               "style": STYLE, "tail": STYLE}


def column_pieces(blocks, n_columns: int, n_unnamed: int) -> np.ndarray:
    """The piece of every column of a forecast's X.

    The first columns are the model's named factors. After them come the components of the unexplained
    block, and after those any columns that hold a part of specific variance in factor form (what the
    classes of one issuer share, and the shock that pending deals take together): those are peers."""
    K = len(blocks)
    out = np.full(n_columns, PEERS)
    out[:K] = [BLOCK_PIECE.get(str(b), INDUSTRY) for b in blocks]
    out[K:K + n_unnamed] = UNNAMED
    return out


@dataclass
class Split:
    ok: np.ndarray
    value: np.ndarray
    var: np.ndarray
    f_hat: np.ndarray
    f_var: np.ndarray


def split(sig: Sigma, r: np.ndarray, piece: np.ndarray, issuer: np.ndarray | None = None) -> Split:
    """Split the returns `r` of the stocks a forecast covers. `piece` gives the piece of each column of sig.X.

    `issuer` is a code per stock. Two classes of one issuer are one company, so each is split given the
    returns of every other COMPANY: its sister class is left out with it. Otherwise the sister class would
    predict all of the company's news, and the company's own piece would be only the spread between the two."""
    r = np.asarray(r, dtype=float)
    ok = np.isfinite(r)
    s = sig if ok.all() else sig.restrict(ok)
    rr, X, F = r[ok], s.X, s.F
    n = len(rr)
    A = s._dsolve(X)
    M = s._inner()
    f_hat = M @ (A.T @ rr)
    AM = A @ M
    lev_k = AM * X
    lev = lev_k.sum(axis=1)
    own_prec = 1.0 / s.d if s.R is None else s._spec()[1].diagonal()
    theta_ii = own_prec - np.einsum("nk,kl,nl->n", A, M, A)
    theta_r = s._dsolve(rr) - A @ f_hat
    own = theta_r / theta_ii

    G = np.zeros((X.shape[1], len(PIECES)))
    G[np.arange(X.shape[1]), piece] = 1.0

    spec = rr - X @ f_hat
    post = (X * f_hat[None, :]) @ G
    post[:, PEERS] += spec
    MX = X @ M
    xMx_k = X * MX
    post_var = np.zeros((n, len(PIECES)))
    FM = F - M
    for g in range(OWN):
        cols = np.nonzero(piece == g)[0]
        if len(cols):
            Xg = X[:, cols]
            post_var[:, g] = np.einsum("nk,kl,nl->n", Xg, FM[np.ix_(cols, cols)], Xg)
    post_var[:, PEERS] += 2.0 * (xMx_k @ G)[:, PEERS] + s.d - xMx_k.sum(axis=1)

    c = lev_k @ G
    c[:, PEERS] += 1.0 - lev
    value = post - own[:, None] * c
    var = post_var - c * c / theta_ii[:, None]
    value[:, OWN], var[:, OWN] = own, 1.0 / theta_ii

    if issuer is not None:
        codes = np.asarray(issuer)[ok]
        order = np.argsort(codes, kind="stable")
        sc = codes[order]
        cut = np.nonzero(sc[1:] != sc[:-1])[0] + 1
        for pos in np.split(order, cut):
            if len(pos) < 2:
                continue

            Dinv_BB = np.diag(1.0 / s.d[pos]) if s.R is None else s._spec()[1][pos][:, pos].toarray()
            Tinv = np.linalg.inv(Dinv_BB - A[pos] @ M @ A[pos].T)
            own_B = Tinv @ theta_r[pos]
            for a, i in enumerate(pos):
                Ci = AM[pos] * X[i][None, :]
                cg = Ci @ G
                cs = -Ci.sum(axis=1)
                cs[a] += 1.0
                cg[:, PEERS] += cs
                value[i] = post[i] - cg.T @ own_B
                var[i] = post_var[i] - np.einsum("jg,jl,lg->g", cg, Tinv, cg)
                value[i, OWN], var[i, OWN] = own_B[a], Tinv[a, a]

    out_v = np.full((len(r), len(PIECES)), np.nan)
    out_var = np.full((len(r), len(PIECES)), np.nan)
    out_v[ok], out_var[ok] = value, np.maximum(var, 0.0)
    return Split(ok=ok, value=out_v, var=out_var, f_hat=f_hat, f_var=np.diag(F).copy())


def risk_split(sig: Sigma, piece: np.ndarray, release_var: np.ndarray | None = None,
               after_var: np.ndarray | None = None) -> np.ndarray:
    """(n, 7) how each stock's forecast variance divides before the day, in the order of RISK.

    A factor column's part is its covariance with the stock's whole return, x_k (F x)_k, so the parts add
    up to the stock's variance. Parts held in factor form that belong to specific variance go to specific.
    `release_var` is the jump variance of a scheduled release inside the horizon and `after_var` what the days
    after the stock's own large move add. Both are taken out of specific."""
    X = sig.X
    G = np.zeros((X.shape[1], len(PIECES)))
    G[np.arange(X.shape[1]), piece] = 1.0
    parts = (X * (X @ sig.F)) @ G
    out = np.zeros((len(sig.d), len(RISK)))
    out[:, :4] = parts[:, :4]
    specific = parts[:, PEERS] + sig.d
    rel = np.zeros(len(sig.d)) if release_var is None else np.clip(release_var, 0.0, specific)
    aft = np.zeros(len(sig.d)) if after_var is None else np.clip(after_var, 0.0, specific - rel)
    out[:, 4], out[:, 5], out[:, 6] = specific - rel - aft, rel, aft
    return out
