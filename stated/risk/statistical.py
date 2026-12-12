"""Statistical forecast benchmark from returns."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import shrinkage
from .engine import Peers, Sigma
from .universe import Panel


class StatisticalExposures:
    """The day's stocks and their capitalization weights, which is all the statistical row is given."""

    names = ["market"]
    blocks = ["market"]

    def __init__(self, panel: Panel):
        self.panel = panel

    def at(self, t: int) -> tuple[np.ndarray, np.ndarray]:
        idx = self.panel.live(t)
        cap = np.nan_to_num(self.panel.cap[t, idx].astype(float))
        return idx, (cap / cap.sum())[:, None]


@dataclass
class StatConfig:
    window: int = 1260
    refresh: int = 21
    min_days: int = 60

    min_share: float = 0.0
    hl_fast: float = 12.0
    hl_slow: float = 250.0
    hl_market_fast: float = 10.0
    fast_weight: float = 0.7
    hl_revert: float = 30.0
    weight: float = 1.0
    clip: float = 8.0
    var_clip: float = 0.0


class StatisticalModel:
    """Same forecast and learn calls as the main model, so the scorecard can walk it forward."""

    def __init__(self, n_securities: int, cfg: StatConfig | None = None):
        self.cfg = cfg or StatConfig()
        S, W = n_securities, self.cfg.window
        self.r_buf = np.full((W, S), np.nan, dtype=np.float32)
        self.z_buf = np.full((W, S), np.nan, dtype=np.float32)
        self.m_buf = np.zeros(W)
        self.days = 0
        self.beta = np.ones(S)
        self.n_obs = np.zeros(S)
        self.num = np.zeros((2, S))
        self.den = np.zeros((2, S))
        self.m_num, self.m_den = np.zeros(2), np.zeros(2)
        self.c_row = np.full(S, -1)
        self.C: np.ndarray | None = None

    def set_issuers(self, issuer: np.ndarray) -> None:
        pass

    def _mix(self, fast: np.ndarray, slow: np.ndarray, h: int) -> np.ndarray:
        """Variance over the next h days from the fast and slow means."""
        phi = 0.5 ** (1.0 / self.cfg.hl_revert)
        w = self.cfg.fast_weight * (1.0 - phi**h) / (1.0 - phi)
        return w * fast + (h - w) * slow

    def _variances(self, idx: np.ndarray, X: np.ndarray, h: int) -> np.ndarray:
        fast = self.num[0, idx] / np.maximum(self.den[0, idx], 1e-12)
        slow = self.num[1, idx] / np.maximum(self.den[1, idx], 1e-12)
        v = self._mix(fast, slow, h)
        known = self.n_obs[idx] >= self.cfg.min_days
        if known.any() and not known.all():
            edges = np.quantile(X[known, 0], [1 / 3, 2 / 3])
            bucket = np.searchsorted(edges, X[:, 0])
            for b in range(3):
                pool = known & (bucket == b)
                v[~known & (bucket == b)] = np.median(v[pool]) if pool.any() else np.median(v[known])
        elif not known.any():
            v[:] = h * 4e-4
        return np.maximum(v, h * 1e-8)

    def _market_var(self, h: int) -> float:
        if self.m_den[1] <= 0:
            return h * 1e-4
        return float(self._mix(self.m_num[0] / self.m_den[0], self.m_num[1] / self.m_den[1], h))

    def forecast(self, idx: np.ndarray, X: np.ndarray, h: int = 1, n_events: np.ndarray | None = None) -> Sigma:
        d = self._variances(idx, X, h)
        peers = None
        if self.C is not None and self.cfg.weight > 0:
            rows = self.c_row[idx]
            pos = np.nonzero(rows >= 0)[0]
            if len(pos) >= 2:
                R = self.cfg.weight * self.C[np.ix_(rows[pos], rows[pos])]
                R[np.diag_indices(len(pos))] = 1.0
                peers = Peers([(pos, R)])
        return Sigma(idx=idx, X=self.beta[idx][:, None].copy(), F=np.array([[self._market_var(h)]]), d=d, horizon=h, R=peers)

    def learn(self, idx: np.ndarray, X: np.ndarray, r: np.ndarray, event: np.ndarray | None = None) -> dict:
        cfg = self.cfg
        f = float(X[:, 0] @ r / X[:, 0].sum())
        psi = self._market_var(1)
        d = self._variances(idx, X, 1)
        u = r - self.beta[idx] * f
        slot = self.days % cfg.window
        self.r_buf[slot], self.z_buf[slot] = np.nan, np.nan
        self.r_buf[slot, idx] = r
        self.z_buf[slot, idx] = np.clip(u / np.sqrt(d), -cfg.clip, cfg.clip)
        self.m_buf[slot] = f
        u2 = u * u
        if cfg.var_clip > 0:
            u2 = np.where(self.n_obs[idx] >= cfg.min_days, np.minimum(u2, cfg.var_clip * d), u2)
        for k, hl in enumerate((cfg.hl_fast, cfg.hl_slow)):
            a = 0.5 ** (1.0 / hl)
            self.num[k, idx] = a * self.num[k, idx] + u2
            self.den[k, idx] = a * self.den[k, idx] + 1.0
        for k, hl in enumerate((cfg.hl_market_fast, cfg.hl_slow)):
            a = 0.5 ** (1.0 / hl)
            self.m_num[k] = a * self.m_num[k] + f * f
            self.m_den[k] = a * self.m_den[k] + 1.0
        self.n_obs[idx] += 1
        self.days += 1
        if self.days >= cfg.min_days and self.days % cfg.refresh == 0:
            self._refresh()
        return {"f": np.array([f]), "u": u, "d": d, "psi_diag": np.array([psi]), "lever": np.zeros(len(idx))}

    def _refresh(self) -> None:
        cfg = self.cfg
        days = min(self.days, cfg.window)
        R, Z, m = self.r_buf[:days].astype(float), self.z_buf[:days].astype(float), self.m_buf[:days]
        have = np.isfinite(R)
        count = have.sum(axis=0)

        num = (np.where(have, R, 0.0) * m[:, None]).sum(axis=0)
        den = (have * (m * m)[:, None]).sum(axis=0)
        self.beta = np.where(count >= cfg.min_days, num / np.maximum(den, 1e-12), 1.0)

        cols = np.nonzero(np.isfinite(Z).sum(axis=0) >= max(cfg.min_share * days, cfg.min_days))[0]
        self.c_row[:] = -1
        self.C = None
        if len(cols) >= 50:
            Zc = np.nan_to_num(Z[:, cols])
            S = Zc.T @ Zc / days
            sd = np.sqrt(np.clip(np.diag(S), 1e-6, None))
            C = shrinkage.qis_from_sample(S / np.outer(sd, sd), days)
            sd = np.sqrt(np.diag(C))
            self.C = C / np.outer(sd, sd)
            self.c_row[cols] = np.arange(len(cols))
