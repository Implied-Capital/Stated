"""Conventional factor covariance with posterior second-moment updates."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def lam(half_life: float) -> float:
    """Forgetting rate of an exponentially weighted average with this half-life in days."""
    return 1.0 - 0.5 ** (1.0 / half_life)


@dataclass
class Config:
    hl_factor_var: float = 40.0  # fast factor variance
    hl_factor_long: float = 500.0  # long-run factor variance level
    hl_corr: float = 250.0  # factor correlations
    hl_spec: float = 60.0  # fast specific variance
    hl_spec_long: float = 500.0  # long-run specific variance level
    revert_factor: float = 60.0  # half-life of reversion to the long-run level, in days
    revert_spec: float = 60.0
    corr_shrink: float = 0.2  # weight on the block-average correlation target
    eig_floor: float = 0.05  # smallest eigenvalue allowed in the correlation matrix
    clip_factor: float = 6.0  # cap on a standardized factor return inside the updates
    clip_spec: float = 5.0  # cap on a standardized specific return inside the updates
    init_factor_vol: float = 0.004  # daily volatility a factor starts with
    var_update: str = "em"  # The public walk-forward interface uses the posterior update.
    var_floor_vol: float = 1e-5  # daily volatility below which a factor is as good as switched off
    score_ridge: float = 1e-3  # relative ridge on the information matrix of the variances
    factor_warmup_days: float = 10.0  # pseudo-observations behind a factor's starting variance
    init_spec_vol: float = 0.02  # daily specific volatility a new stock starts with, if no peers exist
    new_stock_shrink_days: float = 20.0  # pseudo-observations behind a new stock's starting variance
    horizons: tuple[int, ...] = (1, 21)


@dataclass
class Sigma:
    """A covariance forecast in factor form: X F X' + diag(d)."""

    idx: np.ndarray  # positions of the covered securities in the panel
    X: np.ndarray  # n x K exposures
    F: np.ndarray  # K x K factor covariance over the horizon
    d: np.ndarray  # n specific variances over the horizon
    horizon: int = 1
    _M: np.ndarray | None = field(default=None, repr=False)

    def portfolio_var(self, W: np.ndarray) -> np.ndarray:
        """Forecast variance of each row of W (P x n weights)."""
        W = np.atleast_2d(W)
        B = W @ self.X
        return np.einsum("pk,kl,pl->p", B, self.F, B) + (W * W) @ self.d

    def stock_var(self) -> np.ndarray:
        return np.einsum("nk,kl,nl->n", self.X, self.F, self.X) + self.d

    def _inner(self) -> np.ndarray:
        # (F^-1 + X' D^-1 X)^-1, the small matrix in the Woodbury identity.
        if self._M is None:
            Xd = self.X / self.d[:, None]
            self._M = np.linalg.inv(np.linalg.inv(self.F) + self.X.T @ Xd)
        return self._M

    def solve(self, B: np.ndarray) -> np.ndarray:
        """Sigma^-1 B without forming the n x n matrix."""
        B = np.asarray(B, dtype=float)
        one_d = B.ndim == 1
        B2 = B[:, None] if one_d else B
        Db = B2 / self.d[:, None]
        out = Db - (self.X / self.d[:, None]) @ (self._inner() @ (self.X.T @ Db))
        return out[:, 0] if one_d else out

    def precision_diag(self) -> np.ndarray:
        Xd = self.X / self.d[:, None]
        return 1.0 / self.d - np.einsum("nk,kl,nl->n", Xd, self._inner(), Xd)


class FactorModel:
    def __init__(self, names: list[str], blocks: list[str], n_securities: int, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.names, self.blocks = list(names), np.asarray(blocks)
        K = len(names)
        v0 = self.cfg.init_factor_vol**2
        self.f_var = np.full(K, v0)  # fast factor variance
        self.f_long = np.full(K, v0)  # long-run level
        self.corr_m = np.eye(K)  # slow second moment of standardized factor returns
        self.s_var = np.full(n_securities, np.nan)  # fast specific variance, NaN until first seen
        self.s_long = np.full(n_securities, np.nan)
        self.s_obs = np.zeros(n_securities)  # days of returns seen per security
        self.days = 0
        self._corr_cache: np.ndarray | None = None

    # -- factor covariance ---------------------------------------------------

    def correlation(self) -> np.ndarray:
        """Shrunk factor correlation matrix with a floor on its eigenvalues."""
        if self._corr_cache is not None:
            return self._corr_cache
        sd = np.sqrt(np.diag(self.corr_m))
        C = self.corr_m / np.outer(sd, sd)
        a = self.cfg.corr_shrink
        if a > 0:
            target = np.empty_like(C)
            labels = np.unique(self.blocks)
            off = ~np.eye(len(C), dtype=bool)
            for bi in labels:
                for bj in labels:
                    rows, cols = self.blocks == bi, self.blocks == bj
                    sub = C[np.ix_(rows, cols)]
                    mask = off[np.ix_(rows, cols)]
                    target[np.ix_(rows, cols)] = sub[mask].mean() if mask.any() else 0.0
            np.fill_diagonal(target, 1.0)
            C = (1 - a) * C + a * target
        w, Q = np.linalg.eigh(C)
        if w.min() < self.cfg.eig_floor:
            C = (Q * np.maximum(w, self.cfg.eig_floor)) @ Q.T
            s = np.sqrt(np.diag(C))
            C = C / np.outer(s, s)
        self._corr_cache = C
        return C

    @staticmethod
    def _path_sum(fast: np.ndarray, long: np.ndarray, revert_hl: float, h: int) -> np.ndarray:
        """Expected variance summed over the next h days, reverting in logs toward the long-run level."""
        delta = 0.5 ** (1.0 / revert_hl)
        a, abar = np.log(fast), np.log(long)
        s = np.arange(1, h + 1)[:, None]
        return np.exp(abar[None, :] + (delta**s) * (a - abar)[None, :]).sum(axis=0)

    def factor_cov(self, h: int = 1) -> np.ndarray:
        v = self._path_sum(self.f_var, self.f_long, self.cfg.revert_factor, h)
        sd = np.sqrt(v)
        return self.correlation() * np.outer(sd, sd)

    # -- specific variance ---------------------------------------------------

    def _start_new(self, idx: np.ndarray) -> None:
        """Give securities seen for the first time the median variance of the names already known."""
        new = idx[np.isnan(self.s_var[idx])]
        if len(new) == 0:
            return
        known = self.s_var[idx][~np.isnan(self.s_var[idx])]
        start = np.median(known) if len(known) >= 20 else self.cfg.init_spec_vol**2
        self.s_var[new], self.s_long[new] = start, start

    def specific_var(self, idx: np.ndarray, h: int = 1) -> np.ndarray:
        self._start_new(idx)
        return self._path_sum(self.s_var[idx], self.s_long[idx], self.cfg.revert_spec, h)

    # -- one day -------------------------------------------------------------

    def forecast(self, idx: np.ndarray, X: np.ndarray, h: int = 1) -> Sigma:
        return Sigma(idx=idx, X=X, F=self.factor_cov(h), d=self.specific_var(idx, h), horizon=h)

    def learn(self, idx: np.ndarray, X: np.ndarray, r: np.ndarray) -> dict:
        """Update the state with one day's returns r for securities idx with exposures X."""
        cfg = self.cfg
        Psi = self.factor_cov(1)
        d = self.specific_var(idx, 1)
        Xd = X / d[:, None]
        A = X.T @ Xd + np.linalg.inv(Psi)
        V = np.linalg.inv(A)
        f = V @ (Xd.T @ r)
        u = r - X @ f
        lever = np.einsum("nk,kl,nl->n", X, V, X)  # variance the fit absorbed from each stock
        df = float(np.trace(V @ (X.T @ Xd)))

        # Factor second moments. Standardize by the variance forecast made before today.
        sd_prev = np.sqrt(np.diag(Psi))
        psi = np.diag(Psi)
        if cfg.var_update == "em":
            ef2 = np.minimum(f * f + np.diag(V), (cfg.clip_factor * sd_prev) ** 2)
        else:
            Pinv = np.linalg.inv(Psi)
            J = Pinv @ V @ (X.T @ Xd)  # X' Sigma^-1 X, in a form with no cancellation
            J = 0.5 * (J + J.T)
            g = Pinv @ f  # X' Sigma^-1 r
            jd = np.diag(J)
            g2 = np.minimum(g * g, (cfg.clip_factor**2) * jd)  # g^2 / J_kk is chi-squared(1) under the model
            H = J * J
            H[np.diag_indices_from(H)] *= 1.0 + cfg.score_ridge
            ef2 = psi + np.linalg.solve(H, g2 - jd)
        # Early on, average plainly so the starting value is forgotten within weeks.
        lf = max(lam(cfg.hl_factor_var), 1.0 / (self.days + cfg.factor_warmup_days))
        ll = max(lam(cfg.hl_factor_long), 1.0 / (self.days + cfg.factor_warmup_days))
        floor = cfg.var_floor_vol**2
        self.f_var = np.maximum((1 - lf) * self.f_var + lf * ef2, floor)
        self.f_long = np.maximum((1 - ll) * self.f_long + ll * ef2, floor)
        z = np.clip(f / sd_prev, -cfg.clip_factor, cfg.clip_factor)
        lc = lam(cfg.hl_corr)
        self.corr_m = (1 - lc) * self.corr_m + lc * (np.outer(z, z) + V / np.outer(sd_prev, sd_prev))
        self._corr_cache = None

        # Specific variance, with the part of each residual the factors absorbed added back.
        eu2 = np.minimum(u * u + lever, (cfg.clip_spec**2) * d)
        n = self.s_obs[idx]
        # A new stock leans on its starting value for the first weeks, then on its own history.
        ls = np.maximum(lam(cfg.hl_spec), 1.0 / (n + cfg.new_stock_shrink_days))
        lsl = np.maximum(lam(cfg.hl_spec_long), 1.0 / (n + cfg.new_stock_shrink_days))
        self.s_var[idx] = (1 - ls) * self.s_var[idx] + ls * eu2
        self.s_long[idx] = (1 - lsl) * self.s_long[idx] + lsl * eu2
        self.s_obs[idx] = n + 1
        self.days += 1
        return {"f": f, "V": V, "u": u, "lever": lever, "df": df, "d": d, "psi_diag": np.diag(Psi)}
