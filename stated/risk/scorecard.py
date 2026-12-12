from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from riskmodel import paths
from riskmodel.model.engine import Config, FactorModel
from riskmodel.model.panel import Panel
from riskmodel.scorecard import stats
from riskmodel.scorecard.portfolios import Portfolios

LONG_H = 21


@dataclass
class Run:
    name: str
    dates: np.ndarray
    ids: dict[str, list[str]]
    fvar: dict[str, np.ndarray] = field(default_factory=dict)
    ret: dict[str, np.ndarray] = field(default_factory=dict)
    e: np.ndarray | None = None
    factor_names: list[str] = field(default_factory=list)
    f: np.ndarray | None = None
    f_vol: np.ndarray | None = None
    dispersion: np.ndarray | None = None
    extras: dict[str, np.ndarray] = field(default_factory=dict)

def run_model(panel: Panel, exposures, cfg: Config, portfolios: Portfolios, name: str,
              start: int = 0, score_from: int | None = None, end: int | None = None,
              hedges: bool = True, log=None, events: np.ndarray | None = None,
              path_h: int = 0, path_cols: np.ndarray | None = None, option_layer=None,
              option_cut: np.ndarray | None = None, reference: tuple | None = None, model=None,
              deal_layer=None, deal_cut: np.ndarray | None = None, peer_lines=None, peer_close=None,
              ledger=None, schedule=None) -> Run:


    T, S = panel.T, panel.S
    end = T - 1 if end is None else min(end, T - 1)
    score_from = start if score_from is None else score_from

    model = model or FactorModel(exposures.names, exposures.blocks, S, cfg)
    model.set_issuers(np.unique(panel.company, return_inverse=True)[1])
    if getattr(exposures, "peer_parents", None) is not None:
        model.set_peer_parents(exposures.peer_parents)


    ref_expo, ref_model = None, None
    if reference is not None:
        ref_expo = reference[0]
        ref_model = FactorModel(ref_expo.names, ref_expo.blocks, S, reference[1])
        ref_model.set_issuers(np.unique(panel.company, return_inverse=True)[1])
    use_events = events is not None and getattr(cfg, "use_events", True)
    after_days = int(getattr(cfg, "ev_after", 0))
    if option_layer is not None and schedule is not None:
        option_layer.schedule = schedule
    K = len(exposures.names)

    ids = dict(portfolios.ids)
    ids["single"] = [str(s) for s in panel.sec_ids]
    ids["minvar"] = ["minvar"]
    ids["full"] = ["full"]
    has_event = None if events is None else events != 0

    cut = has_event if has_event is not None else None
    if cut is not None:
        ids["event"] = ids["single"]

    reading = None if option_cut is None else option_cut
    if reading is not None:
        ids["optioned"], ids["unoptioned"] = ids["single"], ids["single"]


    if deal_cut is not None:
        ids["deal"] = ids["single"]
        ids["minvarx"] = ["minvarx"]
    if hedges:
        ids["hedge"] = ids["single"]
    run = Run(name=name, dates=panel.dates, ids=ids, factor_names=list(exposures.names))
    for fam, names in ids.items():
        for h in (1, LONG_H):
            run.fvar[f"{fam}@{h}"] = np.full((T, len(names)), np.nan, dtype=np.float32)
            run.ret[f"{fam}@{h}"] = np.full((T, len(names)), np.nan, dtype=np.float32)
    run.e = np.full((T, S), np.nan, dtype=np.float32)
    run.f = np.full((T, K), np.nan, dtype=np.float32)
    run.f_vol = np.full((T, K), np.nan, dtype=np.float32)
    run.dispersion = np.full(T, np.nan)


    if path_h:
        cols = np.arange(S) if path_cols is None else np.asarray(path_cols)
        where = np.full(S, -1)
        where[cols] = np.arange(len(cols))
        run.extras = {
            "path_cols": cols,
            "path_total": np.full((T, len(cols), path_h), np.nan, dtype=np.float32),
            "path_sys": np.full((T, len(cols)), np.nan, dtype=np.float32),
            "path_xi": np.full((T, len(cols)), np.nan, dtype=np.float32),
            "path_bench": np.full((T, len(ids["benchmark"]), path_h), np.nan, dtype=np.float32),
        }

    ret = panel.ret
    sig1 = sv1 = None
    for t in range(start, end):
        idx, X = exposures.at(t)
        if len(idx) < 50:
            continue
        if peer_lines is not None:
            model.set_peer_lines(peer_lines(t))
        if peer_close is not None:
            model.set_peer_closeness(peer_close(t))
        r_next = ret[t + 1, idx].astype(float)
        seen = np.isfinite(r_next)
        Xr = ref_expo.at(t)[1] if ref_expo is not None else None
        if deal_layer is not None:
            deal_layer.apply(t, model)

        if option_layer is not None:

            bw = portfolios.weights(t, idx)["benchmark"][option_layer.bench_row]
            option_layer.apply(t, model, idx, X, bw)
            n1 = None if has_event is None or not use_events else has_event[t + 1:t + 2, idx].sum(axis=0)
            if n1 is not None and schedule is not None:
                n1 = schedule.expected(t, idx, 1)
            sig1 = model.forecast(idx, X, 1, n1)
            sv1 = sig1.stock_var()
            option_layer.remember_day(idx, sv1, float(sig1.portfolio_var(bw)[0]))

        if t >= score_from:
            W = portfolios.weights(t, idx)
            if path_h:
                dp = model.daily_paths(idx, X, path_h, W["benchmark"])
                keep = where[idx] >= 0
                at = where[idx[keep]]
                ex = run.extras
                ex["path_total"][t, at] = (dp["factor"] + dp["specific"])[keep]
                ex["path_sys"][t, at] = (dp["factor"][:, 0] / (dp["factor"][:, 0] + dp["specific"][:, 0]))[keep]
                ex["path_xi"][t, at] = dp["xi"][keep]
                ex["path_bench"][t] = np.where((np.abs(W["benchmark"]).sum(axis=1) > 0)[:, None], dp["portfolio"], np.nan)
            windows = [(1, r_next)]
            if (t - score_from) % LONG_H == 0 and t + LONG_H <= T - 1:
                block = ret[t + 1:t + 1 + LONG_H, idx].astype(float)
                total = np.nansum(block, axis=0)
                total[~np.isfinite(block).any(axis=0)] = np.nan
                windows.append((LONG_H, total))
            for h, r in windows:
                n_act = None if has_event is None else has_event[t + 1:t + 1 + h, idx].sum(axis=0)

                n_ev = n_act if schedule is None or n_act is None else schedule.expected(t, idx, h)
                more = {}
                if after_days and use_events and n_act is not None and h > 1:


                    def coming(m: int) -> np.ndarray:
                        if m < 1:
                            return np.zeros(len(idx))
                        return has_event[t + 1:t + 1 + m, idx].sum(axis=0) if schedule is None else schedule.expected(t, idx, m)
                    more = {"n_after": np.stack([coming(h - k) for k in range(1, after_days + 1)])}

                again = h == 1 and option_layer is not None and not more
                sig = sig1 if again else model.forecast(idx, X, h, n_ev if use_events else None, **more)
                if ref_model is not None:
                    sig = sig.with_variances(ref_model.forecast(idx, Xr, h, n_ev if use_events else None, **more).stock_var())
                r0 = np.nan_to_num(r, nan=0.0)
                sv = sv1 if sig is sig1 else sig.stock_var()
                run.fvar[f"single@{h}"][t, idx] = sv
                run.ret[f"single@{h}"][t, idx] = r
                if n_act is not None:
                    hit = n_act > 0
                    run.fvar[f"event@{h}"][t, idx[hit]] = sv[hit]
                    run.ret[f"event@{h}"][t, idx[hit]] = r[hit]
                if deal_cut is not None:
                    hit = deal_cut[t, idx]
                    run.fvar[f"deal@{h}"][t, idx[hit]] = sv[hit]
                    run.ret[f"deal@{h}"][t, idx[hit]] = r[hit]
                if reading is not None:
                    for fam, hit in (("optioned", reading[t, idx]), ("unoptioned", ~reading[t, idx])):
                        run.fvar[f"{fam}@{h}"][t, idx[hit]] = sv[hit]
                        run.ret[f"{fam}@{h}"][t, idx[hit]] = r[hit]
                for fam, w in W.items():
                    exists = np.abs(w).sum(axis=1) > 0
                    fv = sig.portfolio_var(w)
                    run.fvar[f"{fam}@{h}"][t, exists] = fv[exists]
                    run.ret[f"{fam}@{h}"][t, exists] = (w @ r0)[exists]


                logdet, quad = sig.full_loss(r)
                run.fvar[f"full@{h}"][t, 0] = np.exp(logdet)
                run.ret[f"full@{h}"][t, 0] = np.sqrt(quad * np.exp(logdet))
                wmv = sig.min_variance_weights()
                run.fvar[f"minvar@{h}"][t, 0] = sig.portfolio_var(wmv)[0]
                run.ret[f"minvar@{h}"][t, 0] = wmv @ r0
                if deal_cut is not None:
                    rest = ~deal_cut[t, idx]
                    sub = sig.restrict(rest)
                    wx = sub.min_variance_weights()
                    run.fvar[f"minvarx@{h}"][t, 0] = sub.portfolio_var(wx)[0]
                    run.ret[f"minvarx@{h}"][t, 0] = wx @ r0[rest]
                    if h == 1:
                        run.extras.setdefault("minvar_gross", np.full((T, 2), np.nan))[t] = np.abs(wmv).sum(), np.abs(wmv[~rest]).sum()
                if hedges:
                    hedged, hvar = sig.hedged(r0)
                    run.fvar[f"hedge@{h}"][t, idx] = hvar
                    run.ret[f"hedge@{h}"][t, idx] = np.where(np.isfinite(r), hedged, np.nan)

        if seen.sum() >= 50:
            ev = has_event[t + 1, idx[seen]] if (has_event is not None and use_events) else None
            fit = model.learn(idx[seen], X[seen], r_next[seen], ev)
            if ref_model is not None:
                ref_model.learn(idx[seen], Xr[seen], r_next[seen], ev)
            e = fit["u"] / np.sqrt(fit["d"])
            run.e[t + 1, idx[seen]] = e
            run.f[t + 1] = fit["f"]
            run.f_vol[t + 1] = np.sqrt(fit["psi_diag"])
            run.dispersion[t + 1] = float(np.mean((fit["u"] ** 2 + fit["lever"]) / fit["d"]))
        if log and (t - start) % 250 == 0:
            log(f"  {name}: {panel.dates[t]}  stocks {len(idx)}  factors {K}")
    return run


def summarize(run: Run, first: int | None = None, last: int | None = None) -> dict:
    """Scorecard numbers for one run over rows [first, last)."""
    sl = slice(first, last)
    out = {}
    for key in run.fvar:
        fam, h = key.split("@")
        fv, r = run.fvar[key][sl].astype(float), run.ret[key][sl].astype(float)
        if not np.isfinite(fv).any():
            continue
        s = stats.family_summary(fv, r, min_obs=60 if h == "1" else 12)
        per_year = 252.0 / int(h)
        if fam in ("minvar", "minvarx", "hedge"):


            both = np.isfinite(r) & np.isfinite(fv)
            s["realized_vol"] = float(np.sqrt(np.mean((r * r)[both]) * per_year))
            s["forecast_vol"] = float(np.sqrt(np.mean(fv[both]) * per_year))
        out[key] = s
    e = run.e[sl]
    years = run.dates[sl].astype("datetime64[Y]")
    left = []
    for y in np.unique(years):
        rows = years == y
        if np.isfinite(e[rows]).any(axis=1).sum() >= 200:
            left.append({"year": str(y), **stats.leftover_correlation(e[rows].astype(float))})
    out["leftover"] = left
    return out


def compare(a: Run, b: Run, first: int | None = None, last: int | None = None) -> dict:
    """Loss of run `a` minus loss of run `b` on every family, with Diebold-Mariano statistics."""
    sl = slice(first, last)
    out = {}
    for key in a.fvar:
        if key not in b.fvar or key.startswith(("minvar", "hedge")):
            continue
        la = stats.qlike(a.fvar[key][sl].astype(float), a.ret[key][sl].astype(float))
        lb = stats.qlike(b.fvar[key][sl].astype(float), b.ret[key][sl].astype(float))
        if np.isfinite(la).any() and np.isfinite(lb).any():
            out[key] = stats.diebold_mariano(la, lb)
    return out
