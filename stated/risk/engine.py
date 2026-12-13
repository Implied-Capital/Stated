"""Factor covariance, specific risk, class and peer correlations and event responses."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import warnings

from . import shrinkage


def _logdet(matrix):
    # Some LAPACK builds set floating-point flags even on finite, positive results.
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        sign, value = np.linalg.slogdet(matrix)
    if sign != 1 or not np.isfinite(value):
        raise ValueError("expected a finite log determinant of a positive definite matrix")
    return float(value)


def lam(half_life: float) -> float:
    """Forgetting rate of an exponentially weighted average with this half-life in days."""
    return 1.0 - 0.5 ** (1.0 / half_life)


@dataclass
class Config:
    hl_factor_var: float = 40.0
    hl_factor_long: float = 500.0
    hl_corr: float = 250.0
    hl_spec: float = 60.0
    hl_spec_long: float = 500.0
    revert_factor: float = 60.0
    revert_spec: float = 60.0
    corr_shrink: float = 0.2
    eig_floor: float = 0.05
    clip_factor: float = 6.0
    clip_spec: float = 5.0
    init_factor_vol: float = 0.004
    var_update: str = "em"
    var_floor_vol: float = 1e-5
    score_ridge: float = 1e-3
    factor_warmup_days: float = 10.0
    init_spec_vol: float = 0.02
    new_stock_shrink_days: float = 20.0

    new_level: bool = False

    new_level_pairs: bool = False
    new_level_edges: tuple = (20, 60, 120)
    new_level_clip: float = 50.0
    new_level_prior: float = 200.0
    new_level_burn: int = 70

    hl_level_spec: float = 0.0
    hl_level_long: float = 500.0
    revert_level_spec: float = 60.0

    block_hl: tuple[tuple[str, float], ...] = ()
    block_revert: tuple[tuple[str, float], ...] = ()
    level_clip: float = 10.0

    unexp_window: int = 0
    unexp_max: int = 10
    unexp_margin: float = 1.1
    unexp_min_obs: int = 30
    unexp_floor: float = 0.3

    unexp_scale: float = 1.0

    unexp_past: int = 0
    unexp_half_life: float = 0.0

    uncorrelated_blocks: tuple = ()
    hl_corr_long: float = 0.0
    revert_corr: float = 10.0
    learn_slow_corr: bool = False

    spec_update: str = "em"
    out_cap: float = 0.8

    pair_prior_rho: float = 0.0
    pair_clip: float = 25.0
    pair_prior_days: float = 60.0
    pair_pool_days: float = 250.0
    hl_pair: float = 250.0
    use_events: bool = True
    ev_slope: float = 1.0
    ev_prior_mult: float = 12.0
    ev_prior_events: float = 300.0
    ev_memory_events: float = 8000.0
    ev_stock_prior: float = 4.0
    ev_stock_decay: float = 1.0
    ev_clip: float = 15.0

    ev_level_memory: float = 0.0

    ev_long: float = 0.0

    ev_long_common: float = 0.0

    pair_release_own: float = 1.0
    ev_level_clip: float = 50.0

    ev_after: int = 0
    ev_after_prior: float = 100.0
    ev_after_memory: float = 4000.0
    ev_after_clip: float = 30.0
    ev_after_own: bool = True

    ev_after_cuts: tuple = ()
    ev_after_deals: bool = True

    move_cuts: tuple = ()
    move_bands: tuple = (1, 3, 10)
    move_prior: float = 100.0

    peer_blocks: tuple = ()
    peer_shrink: float = 0.3
    peer_shrink_far: float = 1.0

    peer_keep_noise: float = 0.0
    peer_keep_noise_far: float = -1.0
    peer_keep_floor: float = 0.1

    peer_keep_noise_cross: float = 0.0

    peer_line_near: bool = False
    peer_keep_noise_close: float = 0.0
    peer_keep_noise_close_far: float = 0.0
    peer_line_mean: float = 0.0

    peer_apart_mean: float = 0.0
    peer_refresh: int = 21
    peer_min_obs: int = 120

    peer_release: float = 0.0
    peer_release_cap: float = 0.5

    peer_release_rise: float = 0.0

    peer_release_adds: bool = False

    peer_release_own: float = 0.0

    leftover_weight: float = 0.0
    leftover_window: int = 1250
    leftover_min_days: int = 500
    leftover_min_share: float = 0.6
    xc_blocks: tuple = ()
    xc_tau: float = 0.3
    xc_drift: float = 0.0

    ev_blocks: tuple = ()
    horizons: tuple[int, ...] = (1, 21)


@dataclass
class Peers:
    """Correlation between the specific returns of stocks that are peers.

    `blocks` is a list of (rows, matrix): the rows of the covariance a block covers and their
    correlation matrix, with ones on the diagonal. A stock is in at most one block, and the specific
    returns of stocks in different blocks are uncorrelated.
    """

    blocks: list

    def restrict(self, keep: np.ndarray) -> "Peers":
        """The same correlations for the rows where `keep` is true, renumbered."""
        new = np.cumsum(keep) - 1
        out = []
        for pos, R in self.blocks:
            m = keep[pos]
            if m.sum() >= 2:
                out.append((new[pos[m]], R[np.ix_(m, m)]))
        return Peers(out)

    def _sparse(self, d: np.ndarray, block, alone_value: np.ndarray) -> "sparse.csr_matrix":
        """An n x n sparse matrix holding `block(R, ss)` for each block and `alone_value` on the diagonal of the rest."""
        n, s = len(d), np.sqrt(d)
        alone = np.ones(n, dtype=bool)
        rows, cols, vals = [], [], []
        for pos, R in self.blocks:
            alone[pos] = False
            rows.append(np.repeat(pos, len(pos)))
            cols.append(np.tile(pos, len(pos)))
            vals.append(block(R, np.outer(s[pos], s[pos])).ravel())
        rest = np.nonzero(alone)[0]
        rows, cols = np.concatenate(rows + [rest]), np.concatenate(cols + [rest])
        from scipy import sparse
        return sparse.csr_matrix((np.concatenate(vals + [alone_value[rest]]), (rows, cols)), shape=(n, n))

    def cov(self, d: np.ndarray) -> "sparse.csr_matrix":
        """Specific covariance as a sparse matrix."""
        return self._sparse(d, lambda R, ss: R * ss, d)

    def inv(self, d: np.ndarray) -> tuple:
        """The inverse of the specific covariance as a sparse matrix, and the log determinant of the correlations.

        Kept apart from `cov` because most forecasts are read only for variances, and inverting every block was
        about 40% of the model's own time when both were always built together."""
        Dinv = self._sparse(d, lambda R, ss: np.linalg.inv(R) / ss, 1.0 / d)
        logdet = 0.0
        for _, R in self.blocks:
            logdet += _logdet(R)
        return Dinv, logdet

    def matrices(self, d: np.ndarray) -> tuple:
        """Specific covariance and its inverse as sparse matrices, and the log determinant of the correlations."""
        Dinv, logdet = self.inv(d)
        return self.cov(d), Dinv, logdet


@dataclass
class Sigma:
    """A covariance forecast in factor form: X F X' + D, with D diagonal unless peers are correlated."""

    idx: np.ndarray
    X: np.ndarray
    F: np.ndarray
    d: np.ndarray
    horizon: int = 1
    R: Peers | None = None
    kappa: np.ndarray | None = field(default=None, repr=False)
    _M: np.ndarray | None = field(default=None, repr=False)
    _S: tuple | None = field(default=None, repr=False)
    _Si: tuple | None = field(default=None, repr=False)
    _Xd: np.ndarray | None = field(default=None, repr=False)
    _Sd: np.ndarray | None = field(default=None, repr=False)

    def _cov(self):
        if self._S is None:
            self._S = (self.R.cov(self.d),)
        return self._S[0]

    def _inv(self) -> tuple:
        if self._Si is None:
            self._Si = self.R.inv(self.d)
        return self._Si

    def _spec(self) -> tuple:
        """Specific covariance, its inverse and the log determinant of the correlations."""
        return (self._cov(), *self._inv())

    def _dsolve(self, B: np.ndarray) -> np.ndarray:
        """D^-1 B."""
        if self.R is None:
            return B / (self.d[:, None] if B.ndim == 2 else self.d)
        return self._inv()[0] @ B

    def _dsolve_x(self) -> np.ndarray:
        """D^-1 X, worked out once: it was two thirds of the time of every solve after the first."""
        if self._Xd is None:
            self._Xd = self._dsolve(self.X)
        return self._Xd

    def portfolio_var(self, W: np.ndarray) -> np.ndarray:
        """Forecast variance of each row of W (P x n weights)."""
        W = np.atleast_2d(W)
        B = W @ self.X
        if self.R is None:
            own = (W * W) @ self.d
        elif len(W) < 8:
            own = np.einsum("np,pn->p", self._cov() @ W.T, W)
        else:
            if self._Sd is None:
                self._Sd = self._cov().toarray()
            from scipy import sparse
            own = np.einsum("np,pn->p", np.ascontiguousarray((sparse.csr_matrix(W) @ self._Sd).T), W)
        return np.einsum("pk,kl,pl->p", B, self.F, B) + own

    def stock_var(self) -> np.ndarray:
        return np.einsum("nk,kl,nl->n", self.X, self.F, self.X) + self.d

    def with_variances(self, target: np.ndarray) -> "Sigma":
        """The same correlations with each stock's variance replaced by `target`."""
        s = np.sqrt(target / self.stock_var())
        return Sigma(idx=self.idx, X=self.X * s[:, None], F=self.F, d=self.d * s * s, horizon=self.horizon, R=self.R)

    def _inner(self) -> np.ndarray:
        if self._M is None:
            self._M = np.linalg.inv(np.linalg.inv(self.F) + self.X.T @ self._dsolve_x())
        return self._M

    def solve(self, B: np.ndarray) -> np.ndarray:
        """Sigma^-1 B without forming the n x n matrix."""
        B = np.asarray(B, dtype=float)
        one_d = B.ndim == 1
        B2 = B[:, None] if one_d else B
        Db = self._dsolve(B2)
        out = Db - self._dsolve_x() @ (self._inner() @ (self.X.T @ Db))
        return out[:, 0] if one_d else out

    def precision_diag(self) -> np.ndarray:
        Xd = self._dsolve_x()
        own = 1.0 / self.d if self.R is None else self._inv()[0].diagonal()
        return own - np.einsum("nk,kl,nl->n", Xd, self._inner(), Xd)

    def full_loss(self, r: np.ndarray) -> tuple[float, float]:
        """The spec's full-matrix loss for returns r, per stock: (log det Sigma) / n and (r' Sigma^-1 r) / n.

        Stocks with no return are left out, which in factor form is dropping their rows.
        """
        ok = np.isfinite(r)
        X, d, r = self.X[ok], self.d[ok], np.asarray(r, dtype=float)[ok]
        if self.R is None:
            Xd, rd, logdet_d = X / d[:, None], r / d, np.log(d).sum()
        else:
            Dinv, logdet_r = self._inv() if ok.all() else self.R.restrict(ok).inv(d)
            Xd = self._dsolve_x() if ok.all() else Dinv @ X
            rd, logdet_d = Dinv @ r, np.log(d).sum() + logdet_r
        A = np.linalg.inv(self.F) + X.T @ Xd
        b = X.T @ rd
        logdet = logdet_d + _logdet(self.F) + _logdet(A)
        quad = r @ rd - b @ np.linalg.solve(A, b)
        return float(logdet / len(r)), float(quad / len(r))

    def restrict(self, keep: np.ndarray) -> "Sigma":
        """The covariance of the stocks where `keep` is true."""
        return Sigma(idx=self.idx[keep], X=self.X[keep], F=self.F, d=self.d[keep], horizon=self.horizon,
                     R=None if self.R is None else self.R.restrict(keep))

    def min_variance_weights(self) -> np.ndarray:
        w = self.solve(np.ones(len(self.d)))
        return w / w.sum()

    def hedged(self, r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Each stock's return net of its best hedge in the other stocks, and its forecast variance.

        With Theta = Sigma^-1, the hedged return of stock i is (Theta r)_i / Theta_ii and
        the model's forecast of its variance is 1 / Theta_ii.
        """
        theta_ii = self.precision_diag()
        return self.solve(r) / theta_ii, 1.0 / theta_ii


class FactorModel:
    def __init__(self, names: list[str], blocks: list[str], n_securities: int, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.names, self.blocks = list(names), np.asarray(blocks)

        self.log_f = np.zeros(n_securities)
        self.log_s = np.zeros(n_securities)
        self.deals = None
        self.deals_keep_overlay = True

        self._xc = np.isin(self.blocks, self.cfg.xc_blocks)
        self.xc = np.zeros(n_securities)
        self.xP = np.full(n_securities, self.cfg.xc_tau**2)
        K = len(names)
        labels, code = np.unique(self.blocks, return_inverse=True)
        self._pool = np.zeros((K, len(labels)))
        self._pool[np.arange(K), code] = 1.0
        v0 = self.cfg.init_factor_vol**2
        self.f_var = np.full(K, v0)
        self.f_long = np.full(K, v0)
        self.corr_m = np.eye(K)
        self.corr_long = np.eye(K)
        self.s_var = np.full(n_securities, np.nan)
        self.s_long = np.full(n_securities, np.nan)
        self.s_obs = np.zeros(n_securities)
        self.first_seen = np.full(n_securities, -1)
        self.iss_obs = np.zeros(n_securities)
        self.iss_first = np.full(n_securities, np.inf)
        self.age_num = np.full(len(self.cfg.new_level_edges), float(self.cfg.new_level_prior))
        self.age_den = np.full(len(self.cfg.new_level_edges), float(self.cfg.new_level_prior))
        self.last_release = np.full(n_securities, -10**9)

        self.after_num = np.zeros((len(self.cfg.ev_after_cuts) + 1, max(self.cfg.ev_after, 1)))
        self.after_den = np.zeros_like(self.after_num)
        self.release_size = np.zeros(n_securities, dtype=int)
        self.last_move = np.full(n_securities, -10**9)
        self.move_size = np.zeros(n_securities, dtype=int)

        self.move_num = np.zeros((max(len(self.cfg.move_cuts), 1), len(self.cfg.move_bands)))
        self.move_den = np.zeros_like(self.move_num)
        self.days = 0
        self._corr_cache: dict | None = None

        self.level_s, self.level_s_long = 1.0, 1.0

        self.ev_c, self.ev_n = self.cfg.ev_prior_mult, self.cfg.ev_prior_events
        self.ev_sum, self.ev_cnt = np.zeros(n_securities), np.zeros(n_securities)
        self.ev_level, self.ev_level_n = 1.0, 100.0

        W = int(self.cfg.unexp_window)
        self.e_buf = np.full((W, n_securities), np.nan, dtype=np.float32) if W else None
        self.l_buf = (np.full((int(self.cfg.leftover_window), n_securities), np.nan, dtype=np.float32)
                      if self.cfg.leftover_weight > 0 else None)
        past = int(self.cfg.unexp_past) if (W and self.cfg.unexp_half_life > 0) else 0
        self.w_buf = np.full((past, n_securities), np.nan, dtype=np.float32) if past else None
        self._unexp_cache: tuple | None = None
        self._peer_cache: tuple | None = None
        self.peer_parent: np.ndarray | None = None
        self.peer_line: np.ndarray | None = None
        self.peer_close: np.ndarray | None = None

        self.event_override: dict[int, float] = {}

        self.issuer: np.ndarray | None = None
        self.pair_num: dict[int, float] = {}
        self.pair_den: dict[int, float] = {}
        self.pool_num, self.pool_den = 0.0, 0.0
        self.hl_f = np.full(K, float(self.cfg.hl_factor_var))
        for block, hl in self.cfg.block_hl:
            self.hl_f[self.blocks == block] = hl
        self.revert_f = np.full(K, float(self.cfg.revert_factor))
        for block, hl in self.cfg.block_revert:
            self.revert_f[self.blocks == block] = hl

    def _clean(self, M: np.ndarray) -> np.ndarray:
        """A second-moment matrix of standardized factor returns as a correlation matrix: shrunk
        toward block averages if asked, and with a floor on its eigenvalues."""
        sd = np.sqrt(np.diag(M))
        C = M / np.outer(sd, sd)
        a = self.cfg.corr_shrink
        if a > 0:
            P = self._pool
            n = P.sum(axis=0)
            total, count = P.T @ C @ P, np.outer(n, n)
            total[np.diag_indices_from(total)] -= n
            count[np.diag_indices_from(count)] -= n
            target = P @ (total / np.maximum(count, 1.0)) @ P.T
            np.fill_diagonal(target, 1.0)
            C = (1 - a) * C + a * target
        if self.cfg.uncorrelated_blocks:
            alone = np.isin(self.blocks, self.cfg.uncorrelated_blocks)
            C = C.copy()
            C[alone, :] = 0.0
            C[:, alone] = 0.0
            np.fill_diagonal(C, 1.0)
        w, Q = np.linalg.eigh(C)
        if w.min() < self.cfg.eig_floor:
            C = (Q * np.maximum(w, self.cfg.eig_floor)) @ Q.T
            s = np.sqrt(np.diag(C))
            C = C / np.outer(s, s)
        return C

    def correlation(self, h: int = 1) -> np.ndarray:
        """Factor correlation matrix for a horizon of h days.

        With a long-run half-life set, there are two readings: a fast one and a slow one. A forecast
        for the next day uses the fast reading, and each day further out leans more on the slow one,
        the way a variance reverts to its long-run level.
        """
        if self._corr_cache is None:
            self._corr_cache = {}
        if h in self._corr_cache:
            return self._corr_cache[h]
        if "fast" not in self._corr_cache:
            self._corr_cache["fast"] = self._clean(self.corr_m)
            if self.cfg.hl_corr_long > 0:
                self._corr_cache["slow"] = self._clean(self.corr_long)
        C = self._corr_cache["fast"]
        if self.cfg.hl_corr_long > 0:
            w = float(np.mean(0.5 ** (np.arange(1, h + 1) / self.cfg.revert_corr)))
            C = w * C + (1.0 - w) * self._corr_cache["slow"]
        self._corr_cache[h] = C
        return C

    @staticmethod
    def _path(fast: np.ndarray, long: np.ndarray, revert_hl, h: int, level=1.0, revert_level: float = 60.0) -> np.ndarray:
        """Expected variance on each of the next h days, as an (h, n) array.

        The log variance reverts from its own fast state toward its long-run level, and the common
        level adds a term that dies away at its own rate.
        """
        delta = 0.5 ** (1.0 / np.broadcast_to(np.asarray(revert_hl, dtype=float), fast.shape))
        a, abar = np.log(fast), np.log(long)
        s = np.arange(1, h + 1)[:, None]
        path = abar[None, :] + (delta[None, :] ** s) * (a - abar)[None, :]
        c = np.log(np.broadcast_to(np.asarray(level, dtype=float), a.shape))
        return np.exp(path + (0.5 ** (s / revert_level)) * c[None, :])

    @classmethod
    def _path_sum(cls, fast, long, revert_hl, h: int, level=1.0, revert_level: float = 60.0) -> np.ndarray:
        """Expected variance summed over the next h days."""
        return cls._path(fast, long, revert_hl, h, level, revert_level).sum(axis=0)

    def daily_paths(self, idx: np.ndarray, X: np.ndarray, h: int, W: np.ndarray | None = None, overlay: bool = True) -> dict:
        """Day-by-day variances for the next h days, for option expiries that fall between horizons.

        Returns each stock's factor variance and baseline specific variance on every day ahead, as
        (n, h) arrays, the jump variance of one release, and, when portfolio weights W (P, n) are
        given, each portfolio's variance on every day ahead (without events). `overlay=False` gives
        the returns-based forecast, before the option overlay.
        """
        fpath = self._path(self.f_var, self.f_long, self.revert_f, h)
        self._start_new(idx)
        spec = self._path(self.s_var[idx], self.level_s_long * self.s_long[idx], self.cfg.revert_spec, h,
                          self.level_s, self.cfg.revert_level_spec)
        if self.cfg.new_level:
            spec = spec * self._age_level(idx, h)
        X = self._corrected(idx, X)
        ev_base = self._event_base(X, spec[0], idx)
        if self.cfg.ev_after > 0:
            level, first = self.after_table(), self.days - self.last_release[idx]
            applies, size = self._after_applies(idx), self.release_size[idx]
            for j in range(min(h, self.cfg.ev_after)):
                k = first + j
                m = (k >= 1) & (k <= self.cfg.ev_after)
                if applies is not None:
                    m &= applies
                spec[j, m] *= level[size[m], k[m]]
        up_s = np.exp(self.log_s[idx]) if overlay else np.ones(len(idx))
        if overlay:
            X, spec = X * np.exp(0.5 * self.log_f[idx])[:, None], spec * up_s[None, :]
        fast = self.correlation(1)
        slow = self._corr_cache.get("slow")
        fac = np.empty((len(idx), h))
        port = None if W is None else np.empty((W.shape[0], h))
        WX = None if W is None else W @ X
        for j in range(h):
            sd = np.sqrt(fpath[j])
            if slow is None:
                C = fast
            else:
                w = 0.5 ** ((j + 1) / self.cfg.revert_corr)
                C = w * self._corr_cache["fast"] + (1.0 - w) * slow
            XS = X * sd
            fac[:, j] = np.einsum("nk,nk->n", XS @ C, XS)
            if W is not None:
                WS = WX * sd
                port[:, j] = np.einsum("pk,pk->p", WS @ C, WS) + (W * W) @ spec[j]
        xi, _ = self.event_var(idx, ev_base)
        xi_returns, _ = self.event_var(idx, ev_base, use_override=False)
        return {"factor": fac, "specific": spec.T, "xi": xi * up_s, "xi_returns": xi_returns, "portfolio": port}

    def factor_cov(self, h: int = 1) -> np.ndarray:
        v = self._path_sum(self.f_var, self.f_long, self.revert_f, h)
        sd = np.sqrt(v)
        return self.correlation(h) * np.outer(sd, sd)

    def _start_new(self, idx: np.ndarray) -> None:
        """Give securities seen for the first time the median variance of the names already known."""
        new = idx[np.isnan(self.s_var[idx])]
        if len(new) == 0:
            return
        known = self.s_var[idx][~np.isnan(self.s_var[idx])]
        start = np.median(known) if len(known) >= 20 else self.cfg.init_spec_vol**2
        self.s_var[new], self.s_long[new] = start, start
        self.first_seen[new] = self.days

    def _age(self, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Days of returns the model has seen for each stock, and whether it arrived after the model's first days."""
        n, first = self.s_obs[idx], self.first_seen[idx].astype(float)
        if self.issuer is not None:
            iss = self.issuer[idx]
            n, first = np.maximum(n, self.iss_obs[iss]), np.minimum(first, self.iss_first[iss])
        return n, first >= self.cfg.new_level_burn

    def _age_level(self, idx: np.ndarray, h: int = 1) -> np.ndarray:
        """The level of each of the next h days for stocks new to the model, as (h, n). Ones for the rest."""
        out = np.ones((h, len(idx)))
        if not self.cfg.new_level:
            return out
        n, young = self._age(idx)
        if young.any():
            level = np.append(self.age_num / self.age_den, 1.0)
            ages = n[young][None, :] + np.arange(h)[:, None]
            out[:, young] = level[np.searchsorted(np.asarray(self.cfg.new_level_edges), ages, side="right")]
        return out

    def baseline_var(self, idx: np.ndarray, h: int = 1) -> np.ndarray:
        """Specific variance over the next h days with no scheduled event."""
        self._start_new(idx)
        out = self._path_sum(self.s_var[idx], self.level_s_long * self.s_long[idx], self.cfg.revert_spec, h,
                             self.level_s, self.cfg.revert_level_spec)
        return out * self._age_level(idx, h).mean(axis=0) if self.cfg.new_level else out

    def event_var(self, idx: np.ndarray, base1: np.ndarray, use_override: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """Jump variance of one release for each stock, and its pooled part before the stock's own ratio."""
        cfg = self.cfg
        pooled = self.ev_c * base1**cfg.ev_slope * np.median(base1) ** (1.0 - cfg.ev_slope)
        ratio = (cfg.ev_stock_prior + self.ev_sum[idx]) / (cfg.ev_stock_prior + self.ev_cnt[idx])
        xi = pooled * np.maximum(ratio, 0.1) * self.ev_level
        if self.event_override and use_override:
            for j, sec in enumerate(idx):
                v = self.event_override.get(int(sec))
                if v is not None:
                    xi[j] = v
        return xi, pooled

    def _event_base(self, X: np.ndarray | None, d1: np.ndarray, idx: np.ndarray | None = None) -> np.ndarray:
        """The one-day variance a release's jump is a multiple of (see `ev_blocks` and `ev_long`)."""
        if (self.cfg.ev_long > 0 or self.cfg.ev_long_common > 0) and idx is not None:
            slow = self.level_s_long * self.s_long[idx]
            ok = np.isfinite(slow) & (slow > 0)
            if self.cfg.ev_long_common > 0 and ok.any():
                shift = float(np.mean(np.log(slow[ok])) - np.mean(np.log(d1[ok])))
                d1 = d1 * np.exp(self.cfg.ev_long_common * shift)
            if self.cfg.ev_long > 0:
                d1 = np.where(ok, d1 ** (1.0 - self.cfg.ev_long) * slow ** self.cfg.ev_long, d1)
        if not self.cfg.ev_blocks or X is None:
            return d1
        m = np.isin(self.blocks, self.cfg.ev_blocks)
        if not m.any():
            return d1
        XB = X[:, m]
        return d1 + np.einsum("nk,kl,nl->n", XB, self.factor_cov(1)[np.ix_(m, m)], XB)

    def after_level(self) -> np.ndarray:
        """What a stock's ordinary specific variance is multiplied by on days 0 .. ev_after after its release.
        Day 0 is the release itself, which has its own variance, so its multiple is one."""
        k, prior = self.cfg.ev_after, self.cfg.ev_after_prior
        return np.concatenate([[1.0], (prior + self.after_num.sum(axis=0)[:k]) / (prior + self.after_den.sum(axis=0)[:k])])

    def after_table(self) -> np.ndarray:
        """The same multiples for each size of release-day return, as (size, day after the release)."""
        k, prior = self.cfg.ev_after, self.cfg.ev_after_prior
        level = (prior + self.after_num[:, :k]) / (prior + self.after_den[:, :k])
        return np.concatenate([np.ones((len(level), 1)), level], axis=1)

    def _after_applies(self, idx: np.ndarray) -> np.ndarray | None:
        """False for the targets of pending deals when they are left out, or None when every stock is in."""
        if self.cfg.ev_after_deals or self.deals is None:
            return None
        return self.deals[0][idx] == 1.0

    def _after_extra(self, idx: np.ndarray, base: np.ndarray, h: int, n_after: np.ndarray | None = None):
        """What the days after releases add to specific variance over the next h days. Releases already made
        are the model's own record. `n_after` (ev_after, n) counts the releases still to come whose k-th day
        after falls inside the horizon, k = 1 .. ev_after."""
        K = self.cfg.ev_after
        if K <= 0:
            return 0.0
        more = self.after_level()[1:] - 1.0
        first = self.days - self.last_release[idx]
        k = np.arange(1, K + 1)[:, None]
        count = ((k >= first[None, :]) & (k <= first[None, :] + h - 1)).astype(float)
        applies = self._after_applies(idx)
        if not self.cfg.ev_after_cuts and applies is None:
            if n_after is not None:
                count = count + n_after
            return (base / h) * (more[:, None] * count).sum(axis=0)
        own = (self.after_table()[self.release_size[idx], 1:] - 1.0).T
        total = (own * count).sum(axis=0)
        if n_after is not None:
            total = total + (more[:, None] * n_after).sum(axis=0)
        return (base / h) * (total if applies is None else np.where(applies, total, 0.0))

    def move_level(self) -> np.ndarray:
        """The multiples of the days after a large move learned so far, as (size of move, band of days)."""
        prior = self.cfg.move_prior
        return np.clip((prior + self.move_num) / (prior + self.move_den), 0.7, 6.0)

    def _move_extra(self, idx: np.ndarray, base: np.ndarray, h: int):
        """What the days after a stock's own large move add to its specific variance over the next h days."""
        if not self.cfg.move_cuts:
            return 0.0
        bands = np.asarray(self.cfg.move_bands)
        first = self.days - self.last_move[idx]
        k = np.arange(1, int(bands[-1]) + 1)[:, None]
        inside = (k >= first[None, :]) & (k <= first[None, :] + h - 1)
        level = self.move_level()[self.move_size[idx][None, :], np.searchsorted(bands, k)]
        return (base / h) * ((level - 1.0) * inside).sum(axis=0)

    def _learn_moves(self, idx: np.ndarray, u: np.ndarray, d: np.ndarray, lever: np.ndarray, calm: np.ndarray) -> None:
        """What a day's returns say about the multiples after a large move, and which of them start a count.
        Called by `learn` before the day count moves on."""
        cuts, bands = np.asarray(self.cfg.move_cuts, dtype=float) ** 2, np.asarray(self.cfg.move_bands)
        k = self.days - self.last_move[idx]
        size = self.move_size[idx]

        z2 = u * u / np.maximum(d - lever, 0.2 * d)
        ok = np.isfinite(z2) & calm
        after = ok & (k >= 1) & (k <= bands[-1])
        where = (size[after], np.searchsorted(bands, k[after]))
        np.add.at(self.move_num, where, np.minimum(z2, 100.0)[after])
        np.add.at(self.move_den, where, 1.0)
        big = ok & (z2 >= cuts[0])
        self.last_move[idx[big]] = self.days
        self.move_size[idx[big]] = np.searchsorted(cuts, z2[big], side="right") - 1

    def specific_var(self, idx: np.ndarray, h: int = 1, n_events: np.ndarray | None = None,
                     X: np.ndarray | None = None, n_after: np.ndarray | None = None) -> np.ndarray:
        """Baseline plus the jump variance of every scheduled event inside the horizon, and what the days
        after a release and after a large move add."""
        base = self.baseline_var(idx, h)
        d = base + self._after_extra(idx, base, h, n_after) + self._move_extra(idx, base, h)
        if n_events is None or not np.any(n_events):
            return d
        xi, _ = self.event_var(idx, self._event_base(X, base if h == 1 else self.baseline_var(idx, 1), idx))
        return d + n_events * xi

    def unexplained(self, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Loadings Q (n, m) and variances g (m,) of the block, in standardized units.

        Standardized specific returns have covariance Q diag(g) Q' plus what is left on the diagonal.
        With n stocks and W days, pure noise gives sample eigenvalues up to (1 + sqrt(n / W))^2. A
        sample eigenvalue lam above that edge comes from a true component of variance ell with
        lam = (1 + ell)(1 + gamma / ell), gamma = n / W, and the sample direction's squared cosine
        with the true one is (1 - gamma / ell^2) / (1 + gamma / ell). The block uses ell times that
        cosine, which is the best linear shrinkage of a spiked eigenvalue.
        """
        cfg = self.cfg
        empty = (np.zeros((len(idx), 0)), np.zeros(0))
        if self.e_buf is None or self.days < cfg.unexp_window:
            return empty
        if self._unexp_cache is not None and self._unexp_cache[0] == self.days and np.array_equal(self._unexp_cache[1], idx):
            return self._unexp_cache[2]
        long = getattr(self, "w_buf", None)
        if long is None:
            E = self.e_buf[:, idx].astype(float)
        else:
            E = long[(np.arange(len(long)) + self.days) % len(long)][:, idx].astype(float)
            E = E[np.isfinite(E).any(axis=1)]
        obs = np.isfinite(E).sum(axis=0)
        use = obs >= cfg.unexp_min_obs
        if use.sum() < 100 or (long is not None and len(E) < 60):
            return empty
        Eu = np.clip(np.nan_to_num(E[:, use]), -5.0, 5.0)
        W, n = Eu.shape
        gamma = n / W
        if long is not None:
            w = 0.5 ** (np.arange(W)[::-1] / cfg.unexp_half_life)
            w /= w.sum()
            Eu = Eu * np.sqrt(w * W)[:, None]
            gamma = n / (1.0 / float((w * w).sum()))
        lam, U = np.linalg.eigh(Eu @ Eu.T / W)
        order = np.argsort(-lam)[: cfg.unexp_max]
        keep = [j for j in order if lam[j] > cfg.unexp_margin * (1.0 + np.sqrt(gamma)) ** 2]
        if not keep:
            out = empty
        else:
            lam_k = lam[keep]
            b = lam_k - 1.0 - gamma
            ell = 0.5 * (b + np.sqrt(np.maximum(b * b - 4.0 * gamma, 0.0)))
            cos2 = np.clip((1.0 - gamma / ell**2) / (1.0 + gamma / ell), 0.0, 1.0)
            V = Eu.T @ U[:, keep] / np.sqrt(W * lam_k)
            Q = np.zeros((len(idx), len(keep)))
            Q[use] = V
            out = (Q, ell * cos2 * cfg.unexp_scale)
        self._unexp_cache = (self.days, idx.copy(), out)
        return out

    def set_issuers(self, issuer: np.ndarray) -> None:
        """Integer issuer code of every security. Securities with the same code are classes of one issuer."""
        self.issuer = np.asarray(issuer)

    def _class_groups(self, idx: np.ndarray) -> list[tuple[int, np.ndarray]]:
        """Issuers with more than one class among idx: (issuer code, positions in idx)."""
        if self.issuer is None or self.cfg.pair_prior_rho <= 0:
            return []
        codes = self.issuer[idx]
        order = np.argsort(codes, kind="stable")
        sc = codes[order]
        same = np.nonzero(sc[1:] == sc[:-1])[0]
        if len(same) == 0:
            return []
        out = []
        for code in np.unique(sc[same]):
            out.append((int(code), order[np.searchsorted(sc, code, "left"):np.searchsorted(sc, code, "right")]))
        return out

    def pair_own_share(self, code: int) -> float:
        """Share of a class's specific variance that the issuer's other classes do not share."""
        cfg = self.cfg
        pool = (cfg.pair_pool_days * (1.0 - cfg.pair_prior_rho) + self.pool_num) / (cfg.pair_pool_days + self.pool_den)
        own = (cfg.pair_prior_days * pool + self.pair_num.get(code, 0.0)) / (cfg.pair_prior_days + self.pair_den.get(code, 0.0))
        return float(np.clip(own, 1e-5, 1.0))

    def pair_rho(self, code: int) -> float:
        return 1.0 - self.pair_own_share(code)

    def _class_rho(self, rho: float, k: float | None) -> float:
        """Correlation of two classes of one issuer when a share 1 - k^2 of their variance is a release."""
        if k is None or k >= 1.0:
            return rho
        return rho * k * k + (1.0 - k * k) * (1.0 - self.cfg.pair_release_own * (1.0 - rho))

    def _with_pairs(self, sigma: Sigma) -> Sigma:
        """Move the shared part of each issuer's classes out of the diagonal and into one column per issuer.

        Classes that a peer block already covers are left alone: the block holds their correlation."""
        groups = self._class_groups(sigma.idx)
        if groups and sigma.R is not None:
            covered = np.zeros(len(sigma.idx), dtype=bool)
            for pos, _ in sigma.R.blocks:
                covered[pos] = True
            groups = [(code, pos) for code, pos in groups if not covered[pos].all()]
        if not groups:
            return sigma
        n, K = sigma.X.shape
        P = np.zeros((n, len(groups)))
        d = sigma.d.copy()
        level = None
        if self.cfg.new_level and self.cfg.new_level_pairs:
            level = self._age_level(sigma.idx, sigma.horizon).mean(axis=0)
        for j, (code, pos) in enumerate(groups):
            own, k = self.pair_own_share(code), None if sigma.kappa is None else float(np.mean(sigma.kappa[pos]))
            rho = self._class_rho(1.0 - own, k)
            if level is not None:
                rho += (1.0 if k is None else min(k, 1.0) ** 2) * own * (1.0 - 1.0 / float(level[pos].mean()))
            P[pos, j] = np.sqrt(rho * sigma.d[pos])
            d[pos] = sigma.d[pos] * (1.0 - rho)
        Fa = np.zeros((K + len(groups), K + len(groups)))
        Fa[:K, :K] = sigma.F
        Fa[K:, K:] = np.eye(len(groups))
        return Sigma(idx=sigma.idx, X=np.hstack([sigma.X, P]), F=Fa, d=d, horizon=sigma.horizon, R=sigma.R)

    def set_peer_parents(self, parents: list) -> None:
        """A parent label for every factor column (a line's group, an industry's sector). Stocks whose
        main columns share a parent are peers at one remove, with the heavier shrinkage `peer_shrink_far`."""
        self.peer_parent = np.unique(np.asarray(parents, dtype=str), return_inverse=True)[1]

    def set_peer_lines(self, lines: np.ndarray) -> None:
        """Each security's largest business line in the company record as a code, and -1 where it has no
        record yet. Used only with `peer_line_near`, to say which pairs are close."""
        self.peer_line = np.asarray(lines)

    def set_peer_closeness(self, close: np.ndarray) -> None:
        """How close the company record says each pair of securities is, between 0 and 1, as a square matrix
        over all securities. Used only with `peer_line_near`, and in place of the lines when both are set."""
        self.peer_close = close

    def _peer_estimate(self, idx: np.ndarray, X: np.ndarray) -> list:
        """Peer blocks for the securities idx: (security positions, each one's issuer within the block,
        correlation between the issuers, issuer codes).

        The unit is the issuer. Within a block the correlation of two issuers' specific returns is the
        second moment of their standardized residuals over the window, plus the part the factor fit
        absorbed (x_i' V x_j, the same correction the variances get), less what the unexplained block
        already carries, shrunk toward none.
        """
        cfg = self.cfg
        n, K = len(idx), len(self.names)
        cols = np.nonzero(np.isin(self.blocks, cfg.peer_blocks))[0]
        Xm = X[:, cols]

        main = np.where(Xm.max(axis=1) > 0, cols[Xm.argmax(axis=1)], -1) if len(cols) else np.full(n, -1)
        far = cfg.peer_shrink_far < 1.0 and self.peer_parent is not None
        label = np.where(main >= 0, self.peer_parent[np.maximum(main, 0)], -1) if far else main
        codes = self.issuer[idx] if (self.issuer is not None and cfg.pair_prior_rho > 0) else -1 - np.arange(n)
        _, first, unit = np.unique(codes, return_index=True, return_inverse=True)
        n_units = len(first)
        counts = np.bincount(unit, minlength=n_units)

        def by_issuer(buf: np.ndarray) -> np.ndarray:
            """The buffer's residuals per issuer: its one class, or the average of its classes."""
            E = np.clip(buf[:, idx].astype(float), -cfg.clip_spec, cfg.clip_spec)
            out = E[:, first].copy()
            for u in np.nonzero(counts > 1)[0]:
                cls = E[:, unit == u]
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", category=RuntimeWarning)
                    out[:, u] = np.nanmean(cls, axis=1)
            return out

        Eu = by_issuer(self.e_buf)
        seen = np.isfinite(Eu)
        ok_unit = (seen.sum(axis=0) >= cfg.peer_min_obs) & (label[first] >= 0)

        d1 = self.baseline_var(idx, 1)
        V = np.linalg.inv(np.linalg.inv(self.factor_cov(1)) + X[:, :K].T @ (X[:, :K] / d1[:, None]))
        Xs = X[first][:, :K] / np.sqrt(d1[first])[:, None]
        Q, g = self.unexplained(idx)
        Qu = Q[first]
        main_u, label_u = main[first], label[first]

        close_u = None
        if cfg.peer_line_near and self.peer_close is not None:
            close_u = np.asarray(self.peer_close[np.ix_(idx[first], idx[first])], dtype=float)
        elif cfg.peer_line_near and self.peer_line is not None:
            line_u = self.peer_line[idx][first]
            close_u = ((line_u[:, None] == line_u[None, :]) & (line_u[:, None] >= 0)).astype(float)
        far_noise = cfg.peer_keep_noise if cfg.peer_keep_noise_far < 0 else cfg.peer_keep_noise_far

        def measured(us: np.ndarray) -> np.ndarray:
            """The issuers' correlation over the window, zero where a pair shares too few days."""
            Z, Mk = np.nan_to_num(Eu[:, us]), seen[:, us].astype(float)
            pairs = Mk.T @ Mk
            S = (Z.T @ Z) / np.maximum(pairs, 1.0)
            M = S + Xs[us] @ V @ Xs[us].T - (Qu[us] * g) @ Qu[us].T
            # Roundoff in the factor solve can make the same hedge depend on listing order.
            M = (M + M.T) * .5
            sd = np.sqrt(np.clip(np.diag(M), 0.2, None))
            C = np.where(pairs >= cfg.peer_min_obs, M / np.outer(sd, sd), 0.0)
            np.fill_diagonal(C, 1.0)
            return C

        def by_size(C: np.ndarray, noise: float) -> np.ndarray:
            """The share of a measured correlation that is kept: a signal of its size against this noise."""
            return C * C / (C * C + noise * noise)

        def floored(R: np.ndarray) -> np.ndarray:
            """Weights that differ by entry need not leave a correlation matrix: hold its smallest eigenvalue."""
            w, U = np.linalg.eigh(R)
            if w[0] < cfg.peer_keep_floor:
                R = (U * np.maximum(w, cfg.peer_keep_floor)) @ U.T
                sd = np.sqrt(np.diag(R))
                R = R / np.outer(sd, sd)
            return R

        def by_record(C: np.ndarray, us: np.ndarray, own, near: np.ndarray | None) -> tuple:
            """For pairs the record calls close: where they are, and what is kept of them. `own` is the
            noise size each pair has without the record. With closeness g the noise size runs from there
            to the close one, evenly in one over the square, and the pair is shrunk toward
            `peer_line_mean` times g in place of none. The close noise size is `peer_keep_noise`, or
            `peer_keep_noise_close` for a pair that is close by its industry code as well, or
            `peer_keep_noise_close_far` for one that is not."""
            g = close_u[np.ix_(us, us)]
            s1 = np.full(g.shape, cfg.peer_keep_noise)
            if cfg.peer_keep_noise_close_far > 0:
                s1[~near if near is not None else np.ones(g.shape, dtype=bool)] = cfg.peer_keep_noise_close_far
            if near is not None and cfg.peer_keep_noise_close > 0:
                s1[near] = cfg.peer_keep_noise_close
            own = np.broadcast_to(np.asarray(own, dtype=float), g.shape)
            s2 = np.where(g >= 1.0, s1 * s1, 1.0 / ((1.0 - g) / (own * own) + g / (s1 * s1)))
            mu = cfg.peer_line_mean * g
            told = g > 0.0
            if cfg.peer_apart_mean != 0.0 and near is not None:
                has = np.diag(close_u)[us] > 0.0
                apart = near & has[:, None] & has[None, :]
                mu = mu + cfg.peer_apart_mean * (1.0 - g) * apart
                told = told | apart
            D = C - mu
            return told, mu + D * (D * D / (D * D + s2))

        blocks, in_block, parts = [], np.zeros(n_units, dtype=bool), []
        for lab in np.unique(label_u[ok_unit]):
            us = np.nonzero(ok_unit & (label_u == lab))[0]
            if len(us) < 2:
                continue
            C = measured(us)
            w, U = np.linalg.eigh(C)
            if w[0] < 0.0:
                C = (U * np.maximum(w, 0.0)) @ U.T
                sd = np.sqrt(np.diag(C))
                C = C / np.outer(sd, sd)
            near = main_u[us][:, None] == main_u[us][None, :]
            if cfg.peer_keep_noise > 0:
                keep_far = by_size(C, far_noise) if far_noise > 0 else 1.0 - cfg.peer_shrink_far
                Ru = C * np.where(near, by_size(C, cfg.peer_keep_noise), keep_far)
                if close_u is not None:
                    line, kept = by_record(C, us, np.where(near, cfg.peer_keep_noise, far_noise if far_noise > 0 else cfg.peer_keep_noise), near)
                    Ru = np.where(line, kept, Ru)
                np.fill_diagonal(Ru, 1.0)
                Ru = floored(Ru)
            else:
                keep = np.where(near, 1.0 - cfg.peer_shrink, 1.0 - cfg.peer_shrink_far)
                Ru = keep * C
                np.fill_diagonal(Ru, 1.0)
            pos = np.nonzero(np.isin(unit, us))[0]
            blocks.append((idx[pos], np.searchsorted(us, unit[pos]), Ru, codes[pos]))
            parts.append((us, Ru))
            in_block[us] = True
        if cfg.peer_keep_noise_cross > 0 and cfg.peer_keep_noise > 0 and ok_unit.sum() >= 2:
            us = np.nonzero(ok_unit)[0]
            C = np.clip(measured(us), -1.0, 1.0)
            Ra = C * by_size(C, cfg.peer_keep_noise_cross)
            if close_u is not None:
                line, kept = by_record(C, us, cfg.peer_keep_noise_cross, None)
                Ra = np.where(line, kept, Ra)
            at = np.full(n_units, -1)
            at[us] = np.arange(len(us))
            for pu, Ru in parts:
                Ra[np.ix_(at[pu], at[pu])] = Ru
            np.fill_diagonal(Ra, 1.0)
            Ra = floored(Ra)
            pos = np.nonzero(np.isin(unit, us))[0]
            blocks, parts = [(idx[pos], np.searchsorted(us, unit[pos]), Ra, codes[pos])], [(us, Ra)]
            in_block[us] = True
        if cfg.leftover_weight > 0 and self.days >= cfg.leftover_min_days:
            Lu = by_issuer(self.l_buf)
            days = min(self.days, Lu.shape[0])
            us = np.nonzero(np.isfinite(Lu).sum(axis=0) >= cfg.leftover_min_share * days)[0]
            if len(us) >= 50:
                Z = np.nan_to_num(Lu[:, us])
                S = Z.T @ Z / days
                sd = np.sqrt(np.clip(np.diag(S), 1e-6, None))
                C = shrinkage.qis_from_sample(S / np.outer(sd, sd), days)
                sd = np.sqrt(np.diag(C))
                M = C / np.outer(sd, sd) + Xs[us] @ V @ Xs[us].T - (Qu[us] * g) @ Qu[us].T
                w, U = np.linalg.eigh(M)
                C = (U * np.maximum(w, 0.05)) @ U.T
                sd = np.sqrt(np.diag(C))
                Ra = np.eye(n_units)
                for pu, Ru in parts:
                    Ra[np.ix_(pu, pu)] = Ru
                Ra *= 1.0 - cfg.leftover_weight
                Ra[np.ix_(us, us)] += cfg.leftover_weight * C / np.outer(sd, sd)
                Ra[np.diag_indices(n_units)] = 1.0
                return [(idx.copy(), unit, Ra, codes)]
        for u in np.nonzero((counts > 1) & ~in_block)[0]:
            pos = np.nonzero(unit == u)[0]
            blocks.append((idx[pos], np.zeros(len(pos), dtype=int), np.ones((1, 1)), codes[pos]))
        return blocks

    def _peers(self, idx: np.ndarray, X: np.ndarray, kappa: np.ndarray, level: np.ndarray | None = None) -> Peers | None:
        """Peer correlations for today's securities.

        Classes of one issuer share the issuer's specific return, a share rho of each class's variance,
        so two classes have correlation rho and a class has the issuer's correlations times its root.
        `kappa` is the root of the share of each stock's specific variance that is not a scheduled
        release: a release is the issuer's own news, so only the rest is correlated with peers.
        `level` is the level each stock's ordinary variance carries for being new to the model: it
        raises what the classes of a new company share and leaves the spread between them."""
        cfg = self.cfg
        self._peer_added = None
        if (not cfg.peer_blocks and cfg.leftover_weight <= 0) or self.e_buf is None or self.days < cfg.peer_min_obs:
            return None
        if self._peer_cache is None or self.days - self._peer_cache[0] >= cfg.peer_refresh:
            self._peer_cache = (self.days, self._peer_estimate(idx, X))
        where = np.full(len(self.s_var), -1)
        where[idx] = np.arange(len(idx))
        out = []
        for secs, unit, Ru, codes in self._peer_cache[1]:
            pos = where[secs]
            here = pos >= 0
            if here.sum() < 2:
                continue
            pos, unit, codes = pos[here], unit[here], codes[here]
            count = np.bincount(unit, minlength=len(Ru))
            rho = np.array([self.pair_rho(int(c)) if k > 1 else 1.0 for c, k in zip(codes, count[unit])])
            rho_release = rho
            if level is not None:
                rho = 1.0 - (1.0 - rho) / level[pos]

            ku = np.bincount(unit, weights=kappa[pos], minlength=len(Ru)) / np.maximum(count, 1)
            ju = np.sqrt(np.maximum(1.0 - ku * ku, 0.0))
            ann = np.nonzero((count > 0) & (ju > 1e-9))[0]
            kt, more = ku, None
            G = np.zeros((len(pos), len(ann)))
            if len(ann) and cfg.peer_release > 0:
                Rp = np.maximum(Ru[:, ann], 0.0)
                reach = np.minimum(cfg.peer_release + cfg.peer_release_rise * Rp, 1.0)
                Vp = reach * Rp * ku[:, None] * (ju[ann] / np.maximum(ku[ann], 1e-6))[None, :]
                Vp[ann, np.arange(len(ann))] = 0.0
                if cfg.peer_release_adds:
                    added = np.sqrt(rho)[:, None] * Vp[unit]
                    through = (added * added).sum(axis=1)
                    more = 1.0 + (1.0 + cfg.peer_release_own) * through

                    shared = np.sqrt(cfg.peer_release_own * through)
                else:
                    taken = (Vp * Vp).sum(axis=1)
                    Vp *= np.sqrt(np.minimum(1.0, cfg.peer_release_cap * ku * ku / np.maximum(taken, 1e-300)))[:, None]
                    kt = np.sqrt(np.maximum(ku * ku - (Vp * Vp).sum(axis=1), 0.0))
                G = np.sqrt(rho)[:, None] * Vp[unit]
            if len(ann):
                col = np.full(len(Ru), -1)
                col[ann] = np.arange(len(ann))
                mine = col[unit] >= 0
                G[np.nonzero(mine)[0], col[unit][mine]] = (ju[unit] * np.sqrt(1.0 - cfg.pair_release_own * (1.0 - rho_release)))[mine]
            base = np.sqrt(rho) * kt[unit]
            R = Ru[np.ix_(unit, unit)] * np.outer(base, base)
            if len(ann):
                R = R + G @ G.T
            np.fill_diagonal(R, 1.0)
            if more is not None:
                if cfg.peer_release_own > 0 and count.max() > 1:
                    R = R + np.outer(shared, shared) * (unit[:, None] == unit[None, :])
                np.fill_diagonal(R, more)
                R = R / np.sqrt(np.outer(more, more))
                np.fill_diagonal(R, 1.0)
                if self._peer_added is None:
                    self._peer_added = np.ones(len(idx))
                self._peer_added[pos] = more
            out.append((pos, R))
        return Peers(out) if out else None

    def _corrected(self, idx: np.ndarray, X: np.ndarray) -> np.ndarray:
        """Described exposures with each stock's learned sensitivity applied to the corrected blocks."""
        if not self._xc.any():
            return X
        X = X.copy()
        X[:, self._xc] *= (1.0 + self.xc[idx])[:, None]
        return X

    def set_deals(self, phi0: np.ndarray | None, phia: np.ndarray | None = None, acq: np.ndarray | None = None,
                  jump: np.ndarray | None = None, keep_overlay: bool = True, common: float = 0.0) -> None:
        self.deals = None if phi0 is None else (phi0, phia, acq, jump)
        self.deals_keep_overlay = keep_overlay
        self.deals_common = float(common)

    def _with_deals(self, sig: Sigma, h: int) -> Sigma:
        """The forecast with every live target's return rewritten as
        phi0 * (its own return) + phia * (its acquirer's return) + the deal's own noise.

        Exposures mix row by row. Specific returns mix the same way, so a target paid in shares becomes
        correlated with its acquirer, and a target's correlations with its old peers shrink with phi0."""
        phi0, phia, acq, jump = self.deals
        idx = sig.idx
        n = len(idx)
        where = np.full(len(phi0), -1)
        where[idx] = np.arange(n)
        own, other, to, noise = np.ones(n), np.zeros(n), np.full(n, -1), np.zeros(n)
        common, load = getattr(self, "deals_common", 0.0), np.zeros(n)
        for i in np.nonzero((phi0[idx] != 1.0) | (jump[idx] > 0))[0]:
            j = idx[i]
            a = where[acq[j]] if phia[j] > 0 and acq[j] >= 0 else -1
            if phia[j] > 0 and a < 0:
                continue
            own[i], noise[i] = phi0[j], jump[j] * h * (1.0 - common)
            load[i] = np.sqrt(jump[j] * common)
            if a >= 0:
                other[i], to[i] = phia[j], a
        targets = np.nonzero((own != 1.0) | (noise > 0))[0]
        if len(targets) == 0:
            return sig
        paid = targets[to[targets] >= 0]
        X = sig.X.copy()
        X[targets] *= own[targets, None]
        X[paid] += other[paid, None] * sig.X[to[paid]]
        d = sig.d.copy()
        blocks = [] if sig.R is None else list(sig.R.blocks)
        block_of = np.full(n, -1)
        for b, (pos, _) in enumerate(blocks):
            block_of[pos] = b

        parent: dict = {}

        def unit(i: int) -> tuple:
            return ("block", int(block_of[i])) if block_of[i] >= 0 else ("stock", int(i))

        def find(k: tuple) -> tuple:
            while parent.setdefault(k, k) != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        for i in targets:
            find(unit(i))
            if to[i] >= 0:
                parent[find(unit(i))] = find(unit(to[i]))
        groups: dict = {}
        for k in list(parent):
            groups.setdefault(find(k), []).append(k)
        out = [blk for b, blk in enumerate(blocks) if ("block", b) not in parent]
        local = np.full(n, -1)
        for members in groups.values():
            pos = np.concatenate([blocks[m[1]][0] if m[0] == "block" else np.array([m[1]]) for m in members])
            if len(pos) == 1:
                d[pos] = own[pos] ** 2 * sig.d[pos] + noise[pos]
                continue
            m = len(pos)
            C, at = np.zeros((m, m)), 0
            for kind, which in members:
                size = len(blocks[which][0]) if kind == "block" else 1
                C[at:at + size, at:at + size] = blocks[which][1] if kind == "block" else 1.0
                at += size
            sd = np.sqrt(sig.d[pos])
            C *= np.outer(sd, sd)
            local[pos] = np.arange(m)
            g = np.nonzero((own[pos] != 1.0) | (noise[pos] > 0))[0]
            gp = g[to[pos[g]] >= 0]
            ga = local[to[pos[gp]]]
            M = C.copy()
            M[g] = own[pos[g], None] * C[g]
            M[gp] += other[pos[gp], None] * C[ga]
            C2 = M.copy()
            C2[:, g] = M[:, g] * own[pos[g]][None, :]
            C2[:, gp] += M[:, ga] * other[pos[gp]][None, :]
            C2[g, g] += noise[pos[g]]
            d[pos] = np.diag(C2)
            sd = np.sqrt(d[pos])
            Rn = C2 / np.outer(sd, sd)
            Rn[np.diag_indices(m)] = 1.0
            out.append((pos, Rn))
            local[pos] = -1
        F = sig.F
        if np.any(load > 0):
            K = F.shape[0]
            F = np.zeros((K + 1, K + 1))
            F[:K, :K], F[K, K] = sig.F, h
            X = np.hstack([X, load[:, None]])
        return Sigma(idx=idx, X=X, F=F, d=d, horizon=sig.horizon, R=Peers(out) if out else None, kappa=sig.kappa)

    def forecast(self, idx: np.ndarray, X: np.ndarray, h: int = 1, n_events: np.ndarray | None = None,
                 n_after: np.ndarray | None = None) -> Sigma:
        X = self._corrected(idx, X)
        sig = self._with_pairs(self._forecast(idx, X, h, n_events, n_after))
        lf, ls = self.log_f[idx], self.log_s[idx]
        if self.deals is None:
            return self._with_overlay(sig, lf, ls)
        if self.deals_keep_overlay:
            return self._with_deals(self._with_overlay(sig, lf, ls), h)

        live = (self.deals[0][idx] != 1.0) | (self.deals[3][idx] > 0)
        return self._with_deals(self._with_overlay(sig, np.where(live, 0.0, lf), np.where(live, 0.0, ls)), h)

    def _with_overlay(self, sig: Sigma, lf: np.ndarray, ls: np.ndarray) -> Sigma:
        if np.any(lf != 0.0) or np.any(ls != 0.0):
            K = len(self.names)
            mult = np.hstack([np.repeat(np.exp(0.5 * lf)[:, None], K, axis=1),
                              np.repeat(np.exp(0.5 * ls)[:, None], sig.X.shape[1] - K, axis=1)])
            sig = Sigma(idx=sig.idx, X=sig.X * mult, F=sig.F, d=sig.d * np.exp(ls), horizon=sig.horizon, R=sig.R)
        return sig

    def _forecast(self, idx: np.ndarray, X: np.ndarray, h: int = 1, n_events: np.ndarray | None = None,
                  n_after: np.ndarray | None = None) -> Sigma:
        F, d = self.factor_cov(h), self.specific_var(idx, h, n_events, X, n_after)
        Q, g = self.unexplained(idx)
        base = self.baseline_var(idx, h)
        if self.cfg.ev_after > 0 and not self.cfg.ev_after_own:
            base = base + self._after_extra(idx, base, h, n_after)
        new = self._age_level(idx, h).mean(axis=0) if self.cfg.new_level and self.cfg.new_level_pairs else None
        if len(g) == 0:
            kappa = np.sqrt(np.minimum(base / d, 1.0))
            R = self._peers(idx, X, kappa, new)
            d, kappa = self._with_added(d, kappa)
            return Sigma(idx=idx, X=X, F=F, d=d, horizon=h, R=R, kappa=kappa)

        share = np.minimum((Q * Q) @ g, 1.0 - self.cfg.unexp_floor)
        scale = np.sqrt(share / np.maximum((Q * Q) @ g, 1e-12))
        B = Q * (np.sqrt(base) * scale)[:, None]
        K, m = F.shape[0], len(g)
        Fa = np.zeros((K + m, K + m))
        Fa[:K, :K] = F
        Fa[K:, K:] = np.diag(g)
        left = d - base * share
        kappa = np.sqrt(np.minimum(base * (1.0 - share) / left, 1.0))
        R = self._peers(idx, X, kappa, new)
        left, kappa = self._with_added(left, kappa)
        return Sigma(idx=idx, X=np.hstack([X, B]), F=Fa, d=left, horizon=h, R=R, kappa=kappa)

    def _with_added(self, d: np.ndarray, kappa: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Specific variances with what peers' releases add (`peer_release_adds`), and the root of the share of
        each that is the stock's own ordinary day."""
        more = getattr(self, "_peer_added", None)
        if more is None:
            return d, kappa
        return d * more, kappa / np.sqrt(more)

    def learn(self, idx: np.ndarray, X: np.ndarray, r: np.ndarray, event: np.ndarray | None = None) -> dict:
        """Update the state with one day's returns r for securities idx with exposures X.

        `event` marks the stocks whose return today contains a scheduled release. Their returns
        teach the event state and leave the baseline alone.
        """
        cfg = self.cfg
        X = self._corrected(idx, X)
        Psi = self.factor_cov(1)
        d_base = self.baseline_var(idx, 1)
        event = np.zeros(len(idx), dtype=bool) if event is None else np.asarray(event, dtype=bool)
        if event.any():
            xi, pooled = self.event_var(idx, self._event_base(X, d_base, idx))
            xi_returns = self.event_var(idx, self._event_base(X, d_base, idx), use_override=False)[0] if self.event_override else xi
        if cfg.learn_slow_corr and cfg.hl_corr_long > 0:
            sd1 = np.sqrt(np.diag(Psi))
            Psi = self._corr_cache["slow"] * np.outer(sd1, sd1)

        after, scale = None, None
        if cfg.ev_after > 0:
            since = self.days - self.last_release[idx]
            after = np.where(event | (since < 1) | (since > cfg.ev_after), 0, since).astype(int)
            if after.any():
                scale = self.after_table()[self.release_size[idx], after]
            self.last_release[idx[event]] = self.days
        d_ord = d_base if scale is None else d_base * scale
        if event.any():
            d = d_ord + event * xi
        else:
            d = d_ord
        calm = ~event
        raw_s = self.s_var[idx].copy()
        Xd = X / d[:, None]
        A = X.T @ Xd + np.linalg.inv(Psi)
        V = np.linalg.inv(A)
        f = V @ (Xd.T @ r)
        u = r - X @ f
        lever = np.einsum("nk,kl,nl->n", X, V, X)
        df = float(np.trace(V @ (X.T @ Xd)))

        sd_prev = np.sqrt(np.diag(Psi))
        psi = np.diag(Psi)
        if cfg.var_update == "em":
            ef2 = np.minimum(f * f + np.diag(V), (cfg.clip_factor * sd_prev) ** 2)
        else:
            Pinv = np.linalg.inv(Psi)
            J = Pinv @ V @ (X.T @ Xd)
            J = 0.5 * (J + J.T)
            g = Pinv @ f
            jd = np.diag(J)
            g2 = np.minimum(g * g, (cfg.clip_factor**2) * jd)
            H = J * J
            H[np.diag_indices_from(H)] *= 1.0 + cfg.score_ridge
            ef2 = psi + np.linalg.solve(H, g2 - jd)

        lf = np.maximum(1.0 - 0.5 ** (1.0 / self.hl_f), 1.0 / (self.days + cfg.factor_warmup_days))
        ll = max(lam(cfg.hl_factor_long), 1.0 / (self.days + cfg.factor_warmup_days))
        floor = cfg.var_floor_vol**2
        self.f_var = np.maximum((1 - lf) * self.f_var + lf * ef2, floor)
        self.f_long = np.maximum((1 - ll) * self.f_long + ll * ef2, floor)
        z = np.clip(f / sd_prev, -cfg.clip_factor, cfg.clip_factor)
        lc = lam(cfg.hl_corr)
        moment = np.outer(z, z) + V / np.outer(sd_prev, sd_prev)
        self.corr_m = (1 - lc) * self.corr_m + lc * moment
        if cfg.hl_corr_long > 0:
            lcl = max(lam(cfg.hl_corr_long), 1.0 / (self.days + 20.0))
            self.corr_long = (1 - lcl) * self.corr_long + lcl * moment
        self._corr_cache = None

        if cfg.spec_update == "out":
            h = np.minimum(lever / d, cfg.out_cap)
            spread = d / (1.0 - h)
            if self._xc.any():
                m = self._xc
                own = np.einsum("nk,nk->n", X[:, m], (X @ V)[:, m])
                bundle = (X[:, m] @ f[m] - own * u / (d * (1.0 - h))) / (1.0 + self.xc[idx])
                P = self.xP[idx]
                S = spread + P * bundle * bundle
                gain = P * bundle / S
                surprise = np.clip(u / (1.0 - h), -cfg.clip_spec * np.sqrt(S), cfg.clip_spec * np.sqrt(S))

                learn_it = calm.copy()
                for _, pos in self._class_groups(idx):
                    learn_it[pos] = False
                self.xc[idx] = np.where(learn_it, np.clip(self.xc[idx] + gain * surprise, -0.9, 3.0), self.xc[idx])
                self.xP[idx] = np.where(learn_it, P - gain * bundle * P + cfg.xc_drift**2, P)
            eu2_raw = (u / (1.0 - h)) ** 2 - (spread - d)
            eu2 = np.minimum((u / (1.0 - h)) ** 2, (cfg.clip_spec**2) * spread) - (spread - d)
        else:
            eu2_raw = u * u + lever
            eu2 = np.minimum(eu2_raw, (cfg.clip_spec**2) * d)
        n = self.s_obs[idx]
        level = None
        if cfg.new_level:
            age, late = self._age(idx)
            level = self._age_level(idx, 1)[0]
            bucket = np.searchsorted(np.asarray(cfg.new_level_edges), age, side="right")
            young = calm & late & (bucket < len(cfg.new_level_edges)) & np.isfinite(eu2_raw)
            if young.any():
                ratio = np.clip(eu2_raw * level / d_ord, 0.0, cfg.new_level_clip)
                np.add.at(self.age_num, bucket[young], ratio[young])
                np.add.at(self.age_den, bucket[young], 1.0)

        ls = np.maximum(lam(cfg.hl_spec), 1.0 / (n + cfg.new_stock_shrink_days))
        lsl = np.maximum(lam(cfg.hl_spec_long), 1.0 / (n + cfg.new_stock_shrink_days))
        low = cfg.var_floor_vol**2
        if scale is not None:
            forget = 1.0 - 1.0 / cfg.ev_after_memory
            size = self.release_size[idx]
            for b in range(len(self.after_num)):
                for k in range(1, cfg.ev_after + 1):
                    m = (after == k) & (size == b) & np.isfinite(eu2_raw)
                    if m.any():
                        seen_k = np.clip(eu2_raw[m] / d_base[m], 0.0, cfg.ev_after_clip)
                        self.after_num[b, k - 1] = forget ** m.sum() * self.after_num[b, k - 1] + seen_k.sum()
                        self.after_den[b, k - 1] = forget ** m.sum() * self.after_den[b, k - 1] + m.sum()
            eu2 = eu2 / scale
        if cfg.ev_after > 0 and cfg.ev_after_cuts and event.any():
            z2 = (eu2_raw / d)[event]
            self.release_size[idx[event]] = np.where(np.isfinite(z2), np.searchsorted(np.asarray(cfg.ev_after_cuts, dtype=float), z2, side="right"), 0)
        self.s_var[idx] = np.where(calm, np.maximum((1 - ls) * self.s_var[idx] + ls * eu2, low), self.s_var[idx])
        self.s_long[idx] = np.where(calm, np.maximum((1 - lsl) * self.s_long[idx] + lsl * eu2, low), self.s_long[idx])
        self.s_obs[idx] = n + 1
        if self.issuer is not None:
            np.maximum.at(self.iss_obs, self.issuer[idx], self.s_obs[idx])
            np.minimum.at(self.iss_first, self.issuer[idx], self.first_seen[idx])
        groups = self._class_groups(idx)
        if groups:
            z = u / np.sqrt(d)
            if level is not None and cfg.new_level_pairs:
                z = u / np.sqrt(d - d_base * (1.0 - 1.0 / level))
            keep = 0.5 ** (1.0 / cfg.hl_pair)
            self.pool_num *= keep
            self.pool_den *= keep
            for code, pos in groups:
                own = min(float(z[pos].var(ddof=1)), cfg.pair_clip * self.pair_own_share(code))
                self.pair_num[code] = keep * self.pair_num.get(code, 0.0) + own
                self.pair_den[code] = keep * self.pair_den.get(code, 0.0) + 1.0
                self.pool_num += own / len(groups)
            self.pool_den += 1.0
        if self.e_buf is not None:
            row = self.days % self.e_buf.shape[0]
            self.e_buf[row] = np.nan
            self.e_buf[row, idx[calm]] = (u / np.sqrt(d))[calm]
        if self.l_buf is not None:
            row = self.days % self.l_buf.shape[0]
            self.l_buf[row] = np.nan
            self.l_buf[row, idx[calm]] = (u / np.sqrt(d))[calm]
        if self.w_buf is not None:
            row = self.days % self.w_buf.shape[0]
            self.w_buf[row] = np.nan
            self.w_buf[row, idx[calm]] = (u / np.sqrt(d))[calm]
        if cfg.move_cuts:
            self._learn_moves(idx, u, d, lever, calm)
        self.days += 1

        if event.any():
            ratio = np.clip((eu2_raw[event] - d_base[event]) / pooled[event], -1.0, cfg.ev_clip)
            who = idx[event]
            self.ev_sum[who] = cfg.ev_stock_decay * self.ev_sum[who] + ratio
            self.ev_cnt[who] = cfg.ev_stock_decay * self.ev_cnt[who] + 1.0
            for sec in who:
                self.event_override.pop(int(sec), None)
            n_e = float(event.sum())
            self.ev_c = max(self.ev_c * (1.0 + n_e / (self.ev_n + n_e) * (float(ratio.mean()) - 1.0)), 0.5)
            self.ev_n = min(self.ev_n + n_e, cfg.ev_memory_events)
            if cfg.ev_level_memory > 0:
                seen = np.clip((eu2_raw[event] - d_base[event]) / xi_returns[event], -1.0, cfg.ev_level_clip)
                step = n_e / (self.ev_level_n + n_e) * (float(seen.mean()) - 1.0)
                self.ev_level = float(np.clip(self.ev_level * (1.0 + step), 0.25, 4.0))
                self.ev_level_n = min(self.ev_level_n + n_e, cfg.ev_level_memory)

        cap = cfg.level_clip**2
        if cfg.hl_level_spec > 0:
            b = float(np.mean((np.clip(eu2_raw / d, 0.0, cap) * (d if scale is None else d / scale) / raw_s)[calm]))
            ls_, ll_ = lam(cfg.hl_level_spec), lam(cfg.hl_level_long)
            self.level_s = (1 - ls_) * self.level_s + ls_ * b
            self.level_s_long = (1 - ll_) * self.level_s_long + ll_ * b
        return {"f": f, "V": V, "u": u, "lever": lever, "df": df, "d": d, "psi_diag": np.diag(Psi), "d_base": d_base}
