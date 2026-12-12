"""Translate dated option observations into adjustments to forecast variance."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class OptionConfig:
    w_spec: float = 0.3
    w_market: float = 0.3
    w_spill: float = 0.0
    w_event: float = 0.5

    clean_below: float = 0.02
    priced_above: float = 0.9

    dates: bool = False
    dates_window: int = 750
    dates_refit: int = 21
    dates_min_fit: int = 1500
    share_classes: bool = False

    k_factor: float = 0.0
    k_spec: float = 0.0
    k_level: float = -1.0
    k_spill: float = 1.0
    overlay_half_life: float = 10.0
    min_forward_days: int = 2
    max_log_gap: float = 1.5
    floor_share: float = 0.15
    premium_window: int = 500
    premium_prior: float = 0.9
    phi_prior: float = 0.38
    phi_half_life: float = 250.0

    input: str = "strip"


def _logistic(x: np.ndarray, y: np.ndarray, ridge: float = 1e-3, steps: int = 25) -> np.ndarray:
    """Coefficients of a logistic fit of y on the columns of x, by Newton's method with a small ridge."""
    b = np.zeros(x.shape[1])
    b[1] = 1.0
    for _ in range(steps):
        q = 1.0 / (1.0 + np.exp(-np.clip(x @ b, -30.0, 30.0)))
        grad = x.T @ (q - y) + ridge * len(y) * b
        hess = (x * (q * (1.0 - q))[:, None]).T @ x + ridge * len(y) * np.eye(x.shape[1])
        step = np.linalg.solve(hess, grad)
        b = b - step
        if np.abs(step).max() < 1e-6:
            break
    return b


class OptionLayer:
    def __init__(self, windows: pd.DataFrame, n_rows: int, n_securities: int, index_weights_row: int, cfg: OptionConfig | None = None):
        """`windows` comes from option_windows.build. `index_weights_row` is the row of the index
        fund's proxy portfolio in the benchmark weights."""
        self.cfg = cfg or OptionConfig()
        self.S, self.bench_row = n_securities, index_weights_row

        self.schedule = None
        self._seen: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        self._rule: np.ndarray | None = None
        self._rule_row = -10**9
        self.level = 0.0
        self.dev = np.zeros(n_securities)
        self.read_before = np.zeros(n_securities, dtype=bool)
        cols = ["tau", "u_row", "col", "n_days", "nu_fair", "rv", "rv_first", "events_after", "event_today"]
        w = windows[cols + (["atm_total_var"] if self.cfg.input != "strip" else [])].reset_index(drop=True)
        for key in ("tau", "col", "u_row", "n_days"):
            if not pd.api.types.is_integer_dtype(w[key]) or w[key].isna().any():
                raise ValueError("give integer option dates and security indices")
        if (not w.tau.isin(range(n_rows)).all() or not w.col.isin(range(n_securities + 1)).all()
                or (w.u_row < w.tau + w.n_days - 1).any() or (w.n_days < 1).any()
                or not np.isfinite(w.nu_fair).all() or (w.nu_fair <= 0).any()):
            raise ValueError("invalid option window or expiry before the end of the observation")
        w["is_index"] = w.col == n_securities
        if self.cfg.input != "strip":
            atm = w.atm_total_var.where(np.isfinite(w.atm_total_var) & (w.atm_total_var > 0))
            w = w[w.is_index | atm.notna()].copy()
            other = atm[w.index] if self.cfg.input == "atm" else np.sqrt(atm[w.index] * w.nu_fair)
            w["nu_fair"] = np.where(w.is_index, w.nu_fair, other)
            w = w[cols + ["is_index"]]
        self.by_tau = {int(t): g for t, g in w.groupby("tau")}

        self.premium = {}
        for flag in (False, True):
            x = w[w.is_index == flag]
            ratio = (x.rv / x.nu_fair).clip(upper=20.0)
            a = np.bincount(x.u_row.to_numpy(), weights=ratio.to_numpy(), minlength=n_rows + 1)
            n = np.bincount(x.u_row.to_numpy(), minlength=n_rows + 1).astype(float)
            ca, cn = np.concatenate([[0.0], np.cumsum(a)]), np.concatenate([[0.0], np.cumsum(n)])
            rows = np.arange(n_rows)
            lo = np.maximum(rows - self.cfg.premium_window, 0)
            total, count = ca[rows] - ca[lo], cn[rows] - cn[lo]
            prior_n = 200.0 if not flag else 20.0
            self.premium[flag] = (self.cfg.premium_prior * prior_n + total) / (prior_n + count)
        self.phi_num = {False: 0.0, True: 0.0}
        self.phi_den = {False: 0.0, True: 0.0}
        self.day1 = np.full(n_securities + 1, np.nan)

        st = w[~w.is_index & (w.n_days - 1 >= self.cfg.min_forward_days)]
        self.has_reading = np.zeros((n_rows, n_securities), dtype=bool)
        self.has_reading[st.tau.to_numpy(), st.col.to_numpy()] = True

    def _read_dates(self, t: int, sec: np.ndarray, f: np.ndarray, chance: np.ndarray, implied: np.ndarray,
                    ordinary: np.ndarray, jump: np.ndarray, expiry: np.ndarray, happened: np.ndarray) -> np.ndarray:
        """The chance of an announcement before each reading's expiry, after looking at the reading.

        A reading the schedule is unsure of is described by three numbers: the schedule's own chance, how far
        the quote stands above the stock's ordinary variance set against the jump an announcement would add,
        and the days to expiry. A logistic rule fitted to expired readings turns them into a chance. `happened`
        is what then happened; it is stored with the row of the expiry and read only once that row has passed.
        """
        cfg = self.cfg
        unsure = (chance > cfg.clean_below) & (chance < cfg.priced_above)
        lift = np.log1p(jump / ordinary)
        excess = np.log(np.maximum(implied, 0.1 * ordinary) / ordinary)
        prior = np.clip(chance, 1e-3, 1.0 - 1e-3)
        x = np.column_stack([np.ones(len(f)), np.log(prior / (1.0 - prior)), np.clip(excess - 0.5 * lift, -1.5, 1.5), lift, np.log(f)])
        if t - self._rule_row >= cfg.dates_refit:
            self._rule_row = t
            keep = [(u, a, y) for u, a, y in self._seen if u.max() > t - cfg.dates_window]
            self._seen = keep
            if keep:
                u, a, y = (np.concatenate(v) for v in zip(*keep))
                done = (u <= t) & (u > t - cfg.dates_window)
                if done.sum() >= cfg.dates_min_fit and 0 < y[done].sum() < done.sum():
                    self._rule = _logistic(a[done], y[done].astype(float))
        if unsure.any():
            self._seen.append((expiry[unsure], x[unsure], happened[unsure]))
        out = chance.copy()
        if self._rule is not None and unsure.any():
            out[unsure] = 1.0 / (1.0 + np.exp(-(x[unsure] @ self._rule)))

            views = {}
            for one in np.unique(sec[unsure]):
                m = np.nonzero(sec == one)[0]
                m = m[np.argsort(f[m], kind="stable")]
                out[m] = np.maximum.accumulate(out[m])
                days, last = np.unique(f[m], return_index=True)
                views[int(one)] = (days, out[m][last])
            self.schedule.set_views(t, views)
        return out

    def phi(self, is_index: bool) -> float:
        prior_weight = 50.0
        return (self.cfg.phi_prior * prior_weight + self.phi_num[is_index]) / (prior_weight + self.phi_den[is_index])

    def remember_day(self, idx: np.ndarray, stock_var: np.ndarray, index_var: float) -> None:
        """Store the one-day forecast just made, to take the rest of that day out of tomorrow's readings."""
        self.day1[:] = np.nan
        self.day1[idx] = stock_var
        self.day1[self.S] = index_var

    def _set_overlay(self, model) -> None:
        """A stock's gap is the day's average plus its own part. Stocks never read get the average alone."""
        cfg = self.cfg
        level = np.where(self.read_before, self.level, cfg.k_spill * self.level)
        model.log_f[:] = (cfg.k_factor if cfg.k_level < 0 else cfg.k_level) * level + cfg.k_factor * self.dev
        model.log_s[:] = (cfg.k_spec if cfg.k_level < 0 else cfg.k_level) * level + cfg.k_spec * self.dev

    def apply(self, t: int, model, idx: np.ndarray, X: np.ndarray, bench_w: np.ndarray) -> dict:
        """Move the model's states toward the readings dated row t. Call after the model has learned day t."""
        cfg = self.cfg
        g = self.by_tau.get(t)
        out = {"stocks": 0, "market_gap": np.nan, "mean_gap": np.nan, "events": 0}
        overlay = cfg.k_factor != 0.0 or cfg.k_spec != 0.0
        if overlay:
            fade = 0.5 ** (1.0 / cfg.overlay_half_life)
            self.level *= fade
            self.dev *= fade
            self._set_overlay(model)
        if g is None or not np.isfinite(self.day1).any():
            return out
        col = g.col.to_numpy()
        day1 = self.day1[col]

        first = ~pd.Series(col).duplicated().to_numpy() & (g.event_today.to_numpy() == 0) & np.isfinite(day1)
        decay = 0.5 ** (1.0 / cfg.phi_half_life)
        for flag in (False, True):
            m = first & (g.is_index.to_numpy() == flag)
            if m.any():
                scale = 1.0 / m.sum()
                self.phi_num[flag] = decay * self.phi_num[flag] + scale * float(g.rv_first.to_numpy()[m].sum() / np.mean(day1[m]))
                self.phi_den[flag] = decay * self.phi_den[flag] + 1.0
        fwd = g.n_days.to_numpy() - 1
        usable = (fwd >= cfg.min_forward_days) & np.isfinite(day1) & (g.event_today.to_numpy() == 0)
        H = int(fwd[usable].max()) if usable.any() else 0
        if H == 0:
            return out
        nu = g.nu_fair.to_numpy()

        ix = usable & g.is_index.to_numpy()
        if ix.any() and cfg.w_market > 0:
            path = model.daily_paths(idx, X, H, bench_w[None, :], overlay=False)["portfolio"][0]
            have = np.cumsum(path)[fwd[ix] - 1]
            implied = self.premium[True][t] * nu[ix] - self.phi(True) * day1[ix]
            gap = np.clip(np.log(np.maximum(implied, 0.1 * have) / have), -cfg.max_log_gap, cfg.max_log_gap)
            mg = float(np.average(gap, weights=fwd[ix]))
            k = model.names.index("market")
            model.f_var[k] *= np.exp(cfg.w_market * mg)
            out["market_gap"] = mg

        where = np.full(self.S + 1, -1)
        where[idx] = np.arange(len(idx))
        pos = where[col]
        st = usable & ~g.is_index.to_numpy() & (pos >= 0)
        if not st.any():
            return out
        paths = model.daily_paths(idx, X, H, overlay=False)
        cf, cs = np.cumsum(paths["factor"], axis=1), np.cumsum(paths["specific"], axis=1)
        p, f = pos[st], fwd[st]
        fac, spec = cf[p, f - 1], cs[p, f - 1]
        implied_total = self.premium[False][t] * nu[st] - self.phi(False) * day1[st]
        if self.schedule is None:
            raise ValueError("option windows require an as-of announcement schedule")
        else:
            chance = self.schedule.chance(t, idx[p], f)
            if cfg.dates:
                ordinary = fac * np.exp(model.log_f[idx][p]) + spec * np.exp(model.log_s[idx][p])
                jump = paths["xi_returns"][p] * np.exp(model.log_s[idx][p])
                chance = self._read_dates(t, idx[p], f, chance, implied_total, ordinary, jump,
                                          g.u_row.to_numpy()[st], g.events_after.to_numpy()[st] > 0)
            clean, priced = chance < cfg.clean_below, chance > cfg.priced_above
        implied_spec = np.maximum(implied_total - fac, cfg.floor_share * np.maximum(implied_total, 1e-12))
        gap = np.clip(np.log(implied_spec / spec), -cfg.max_log_gap, cfg.max_log_gap)

        num = np.bincount(p[clean], weights=(gap * f)[clean], minlength=len(idx))
        den = np.bincount(p[clean], weights=f[clean].astype(float), minlength=len(idx))
        has = den > 0
        stock_gap = np.where(has, num / np.maximum(den, 1e-12), 0.0)
        have_total = fac + spec
        gap_total = np.clip(np.log(np.maximum(implied_total, 0.1 * have_total) / have_total), -cfg.max_log_gap, cfg.max_log_gap)
        total_gap = np.where(has, np.bincount(p[clean], weights=(gap_total * f)[clean], minlength=len(idx)) / np.maximum(den, 1e-12), 0.0)
        if cfg.share_classes and model.issuer is not None:
            code = np.unique(model.issuer[idx], return_inverse=True)[1]
            read = np.bincount(code, weights=has.astype(float))[code]
            total = np.bincount(code, weights=np.where(has, stock_gap, 0.0))[code]
            shared = (np.bincount(code)[code] > 1) & (read > 0)
            stock_gap = np.where(shared, total / np.maximum(read, 1.0), stock_gap)
            total_t = np.bincount(code, weights=np.where(has, total_gap, 0.0))[code]
            total_gap = np.where(shared, total_t / np.maximum(read, 1.0), total_gap)
            has = has | shared
        if has.any():
            mean_gap = float(stock_gap[has].mean())
            move = np.where(has, cfg.w_spec * stock_gap, cfg.w_spill * mean_gap)
            model.s_var[idx] *= np.exp(move)
            if overlay:
                who = idx[has]
                self.level = float(total_gap[has].mean())
                self.dev[who] = total_gap[has] - self.level
                self.read_before[who] = True
                self._set_overlay(model)
            out["stocks"], out["mean_gap"] = int(has.sum()), mean_gap

        ev = priced & (cfg.w_event > 0)
        if ev.any():
            base_after = spec * np.exp(np.where(has[p], cfg.w_spec * stock_gap[p], 0.0) + model.log_s[idx][p])
            jump = implied_total - fac * np.exp(model.log_f[idx][p]) - base_after
            order = np.argsort(f)
            seen = set()
            xi_model = paths["xi_returns"]
            for j in order:
                if not ev[j] or p[j] in seen:
                    continue
                seen.add(int(p[j]))
                implied_xi = max(jump[j], 0.1 * xi_model[p[j]])
                blended = float(np.exp((1 - cfg.w_event) * np.log(xi_model[p[j]]) + cfg.w_event * np.log(implied_xi)))
                sec = int(idx[p[j]])
                model.event_override[sec] = blended / float(np.exp(model.log_s[sec]))
            out["events"] = len(seen)
        return out
