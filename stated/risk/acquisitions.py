"""Deal terms, revisions, resolutions and price-dependent covariance for pending transactions."""

from __future__ import annotations

import json
import re
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .universe import Panel

EASTERN = ZoneInfo("America/New_York")
_SUFFIX = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "the", "holdings", "holding",
           "group", "trust", "de", "sa", "nv", "ag", "and", "of", "parent"}


def _tokens(name: str) -> list[str]:
    return [w for w in re.sub(r"[^a-z0-9 ]+", "", name.lower().replace("&", " and ").replace("-", " ").replace(".", "")).split() if w not in _SUFFIX]


def same_company(a: str | None, b: str | None) -> bool:
    """Two names of one company: the same words once suffixes are dropped, the same two leading words, a
    one-word name that leads the other, or all but one of the shorter name's words in the longer."""
    ta, tb = _tokens(a or ""), _tokens(b or "")
    if not ta or not tb:
        return False
    if "".join(ta) == "".join(tb):
        return True
    short, long = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) == 1:
        return short[0] == long[0]
    return short[:2] == long[:2] or sum(w in long for w in short) >= len(short) - (len(short) > 2)


def readings(store):
    """Read all cited acquisition events visible in a Stated folder, on their evidence clock."""
    from ..base_release.acquisition_filings import KEY, available

    fields = ("key", "cik", "accepted", "event", "role", "acquirer", "target", "cash_per_share",
              "exchange_ratio", "stock_value_per_share", "choice", "other", "close_by", "record_id")
    rows, after = [], None
    while True:
        page = store.feature_values(KEY, after=after)
        for value in page.values:
            record = store.read(value["id"])
            for event in record.attributes.get("events", ()):
                if event["event"] == "none":
                    continue
                evidence = [value["evidence"][i] for i in event["evidence"]]
                accepted = available(event, max(c["source"]["published"] for c in evidence))
                if (accepted != event["accepted"] or accepted[:10] != record.as_of
                        or any(event["cik"] not in [c["source"]["cik"], *c["source"].get("other_ciks", [])]
                               for c in evidence)):
                    raise ValueError(f"acquisition evidence mismatch on {record.id}")
                rows.append(event | {"record_id": record.id})
        if not page.has_more:
            break
        after = page.values[-1]["id"]
    frame = pd.DataFrame(rows, columns=fields)
    frame["accepted"] = pd.to_datetime(frame["accepted"], utc=True).dt.tz_convert(EASTERN)
    return frame.sort_values("accepted", kind="stable").reset_index(drop=True)


def first_close(dates: np.ndarray, accepted: pd.Timestamp) -> int:
    """Row of the first close at or after `accepted` (Eastern)."""
    if accepted.tzinfo is not None:
        accepted = accepted.tz_convert(EASTERN)
    day = np.datetime64(accepted.date())
    row = int(np.searchsorted(dates, day))
    if row < len(dates) and dates[row] == day and accepted.hour >= 16:
        row += 1
    return row


def _has_terms(r) -> bool:
    return any(pd.notna(v) for v in (r.cash_per_share, r.exchange_ratio, r.stock_value_per_share))


def segments(g: pd.DataFrame, rows: list[int], T: int, max_days: int, starts: tuple, followups: bool) -> list[dict]:
    out: list[dict] = []
    cur = None
    for k, r in enumerate(g.itertuples()):
        row = rows[k]
        if row >= T or row < 1:
            continue
        if cur is not None and row >= cur["limit"]:
            cur = None
        follow = str(r.key).endswith("f")
        if follow and (not followups or cur is None or row <= cur["start"]):
            continue
        new = None
        if follow:
            same = isinstance(r.acquirer, str) and isinstance(cur["r"].acquirer, str) and same_company(r.acquirer, cur["r"].acquirer)
            if (r.event == "ended" and (r.role == "target" or not isinstance(r.target, str))) or (r.event == "completed" and r.role == "target"):
                cur["stop"], cur = row, None
            elif r.role == "target" and _has_terms(r) and (
                    (r.event == "agreement" and not same and isinstance(r.acquirer, str)) or r.event == "change"
                    or (r.event == "agreement" and not _has_terms(cur["r"]))):
                another = r.event == "agreement" and not same
                new = {"r": r, "start": row, "base": cur["base"], "limit": row + max_days if another else cur["limit"],
                       "acquirer": r.acquirer if isinstance(r.acquirer, str) else cur["acquirer"]}
        elif r.event in ("ended", "completed"):
            if cur is not None and row > cur["start"]:
                cur["stop"], cur = row, None
        elif r.event in starts and r.role == "target":
            base = cur["base"] if followups and cur is not None and row > cur["start"] else row - 1
            new = {"r": r, "start": row, "base": base, "limit": row + max_days, "acquirer": r.acquirer}
        if new is not None:
            if cur is not None and row > cur["start"]:
                cur["stop"] = row
            new["stop"] = None
            out.append(new)
            cur = new
    for s in out:
        if s["stop"] is None:
            s["stop"] = min(s["limit"], T)
    return out


def episodes(panel: Panel, readings: pd.DataFrame, *, prices, meta, max_days: int = 500, offers: bool = False, followups: bool = True) -> pd.DataFrame:
    """One row per target security and deal, on the panel's rows. `end` is exclusive."""
    prices = prices.copy()
    prices["date"] = pd.to_datetime(prices["date"]).to_numpy().astype("datetime64[D]")
    close = prices.pivot_table(index="date", columns="security_id", values="close", aggfunc="last")
    close = close.reindex(index=pd.Index(panel.dates.astype("datetime64[D]")), columns=pd.Index(panel.sec_ids)).to_numpy()
    names = {r.cik: [r.name] + [f["name"] for f in json.loads(r.former_names or "[]")] for r in meta.itertuples()}
    cols_of: dict[str, list[int]] = {}
    for j, c in enumerate(panel.company):
        cols_of.setdefault(c, []).append(j)
    T = panel.T
    starts = ("agreement", "offer") if offers else ("agreement",)
    out = []
    for cik, g in readings.groupby("cik"):
        g = g.sort_values("accepted")
        rows = [first_close(panel.dates, a) for a in g.accepted]
        for s in segments(g, rows, T, max_days, starts, followups):
            r, start, base = s["r"], s["start"], s["base"]

            acq = -1
            if isinstance(s["acquirer"], str):
                hits = [c for c, ns in names.items() if c != cik and c in cols_of and any(same_company(s["acquirer"], n) for n in ns)
                        and any(panel.member[start - 1, j] for j in cols_of[c])]
                if len(hits) == 1:
                    live = [j for j in cols_of[hits[0]] if panel.member[start - 1, j]]
                    acq = max(live, key=lambda j: np.nan_to_num(panel.cap[start - 1, j]))
            for j in cols_of.get(cik, []):
                if not np.isfinite(close[base, j]):
                    continue
                out.append({"col": j, "cik": cik, "key": r.key, "event": r.event, "start": start, "end": s["stop"],
                            "cash": r.cash_per_share, "ratio": r.exchange_ratio, "stock_value": r.stock_value_per_share,
                            "choice": bool(r.choice), "other": r.other, "acquirer": s["acquirer"], "acq_col": acq,
                            "base": base, "p_pre": float(close[base, j]), "close_by": r.close_by})
    ep = pd.DataFrame(out)
    ep.attrs["close"] = close
    return ep


def pending(panel: Panel, ep: pd.DataFrame) -> np.ndarray:
    """Rows by securities: the security is the target of an agreed deal that has not ended, whatever its terms."""
    out = np.zeros((panel.T, panel.S), dtype=bool)
    for e in ep.itertuples():
        out[e.start:e.end, e.col] = True
    return out


class DealLayer:
    PI_BANDS = (0.3, 0.5, 0.7, 0.8, 0.9, 0.95, 0.98)

    def __init__(self, panel: Panel, ep: pd.DataFrame, prior_var: float = 5e-4, prior_days: float = 500.0,
                 floor_premium: float = 0.15, share_legs: bool = True, above_offer: float = 0.05,
                 keep_overlay: bool = True, noise: str = "pooled", noise_prior_days: float = 100.0,
                 stress: float = 0.0, stress_half_life: float = 10.0, common: bool = False, common_prior_pairs: float = 2000.0):
        T, S = panel.T, panel.S
        self.keep_overlay = keep_overlay
        self.noise = noise
        self.common = common
        bands = np.array(self.PI_BANDS)
        nb = len(bands) + 1
        self.band = np.full((T, S), -1, dtype=np.int8)
        sq_b, n_b = np.zeros((T, 2 * nb)), np.zeros((T, 2 * nb))
        close = ep.attrs["close"]
        cap, r0 = np.nan_to_num(panel.cap), np.nan_to_num(panel.ret)
        market = np.zeros(T)
        for t in range(1, T):
            w = np.where(panel.member[t - 1], cap[t - 1], 0.0)
            market[t] = w @ r0[t] / max(w.sum(), 1e-300)
        cum = np.cumsum(np.log1p(market))

        fast, keep = np.zeros(T), 0.5 ** (1.0 / stress_half_life)
        for t in range(1, T):
            fast[t] = keep * fast[t - 1] + (1.0 - keep) * market[t] ** 2
        slow = np.cumsum(market ** 2) / np.maximum(np.arange(T), 1)
        warm = np.arange(T) >= 60
        self.stress = np.where(warm, np.clip(fast / np.maximum(slow, 1e-12), 0.1, 100.0), 1.0) ** stress if stress > 0 else np.ones(T)
        self.phi0 = np.ones((T, S), dtype=np.float32)
        self.phia = np.zeros((T, S), dtype=np.float32)
        self.kappa = np.zeros((T, S), dtype=np.float32)
        self.pi = np.full((T, S), np.nan, dtype=np.float32)
        self.acq = np.full((T, S), -1, dtype=np.int32)
        self.floored = np.zeros((T, S), dtype=bool)
        sq, n = np.zeros(T), np.zeros(T)
        for e in ep.itertuples():
            j, a = e.col, e.acq_col
            cash = 0.0 if pd.isna(e.cash) else float(e.cash)
            ratio = 0.0 if pd.isna(e.ratio) else float(e.ratio)
            fixed = 0.0 if pd.isna(e.stock_value) else float(e.stock_value)
            if cash + ratio + fixed <= 0 or (ratio > 0 and (a < 0 or not share_legs)):
                continue
            either = bool(e.choice) and cash > 0 and ratio > 0
            w_cash = w_shares = 1.0
            before = np.nan
            last = (np.nan, -1)
            for t in range(e.start, min(e.end, T)):
                P, Pa = close[t, j], (close[t, a] if ratio > 0 else 0.0)
                if not (np.isfinite(P) and np.isfinite(Pa)) or P <= 0:
                    before, last = np.nan, (np.nan, -1)
                    continue
                if either:
                    both, one = cash + ratio * Pa + fixed, 0.5 * (cash + ratio * Pa) + fixed
                    w_cash = w_shares = 1.0 if abs(np.log(P / both)) < abs(np.log(P / one)) else 0.5
                    either = False
                V = w_cash * cash + fixed + w_shares * ratio * Pa
                if not 0.5 * P < V < 2.0 * P or P > (1.0 + above_offer) * V:
                    before, last = np.nan, (np.nan, -1)
                    continue
                Pf = e.p_pre * np.exp(cum[t] - cum[e.base])
                prem = max(V - Pf, floor_premium * P)
                pi = float(np.clip(1.0 - (V - P) / prem, 0.0, 1.0))
                self.floored[t, j] = V - Pf < floor_premium * P
                self.pi[t, j] = pi

                self.phi0[t, j] = (1.0 - pi) * min(Pf, V, P) / P
                self.phia[t, j] = pi * w_shares * ratio * Pa / P
                self.kappa[t, j] = prem / P
                self.acq[t, j] = a if ratio > 0 else -1
                band = int(np.searchsorted(bands, pi, side="right")) + (nb if self.floored[t, j] else 0)
                self.band[t, j] = band
                if last[1] >= 0 and (last[1] >= nb) == (band >= nb):
                    sq_b[t, last[1]] += (pi - last[0]) ** 2 / self.stress[t - 1]
                    n_b[t, last[1]] += 1
                last = (pi, band)
                if self.floored[t, j]:
                    before = np.nan
                    continue
                if np.isfinite(before):
                    sq[t] += (pi - before) ** 2
                    n[t] += 1
                before = pi
        self.v_pi = (prior_var * prior_days + np.cumsum(sq)) / (prior_days + np.cumsum(n))
        self.v_band = (self.v_pi[:, None] * noise_prior_days + np.cumsum(sq_b, axis=0)) / (noise_prior_days + np.cumsum(n_b, axis=0))
        self.live = np.isfinite(self.pi)

        self.rho = np.zeros(T)
        if common:
            pi, band = self.pi.astype(float), self.band.astype(int)
            both = (band[1:] >= 0) & (band[:-1] >= 0) & ((band[1:] >= nb) == (band[:-1] >= nb))
            var = np.take_along_axis(self.v_band[:-1], np.maximum(band[:-1], 0), axis=1) * self.stress[:-1, None]
            z = np.where(both, (pi[1:] - pi[:-1]) / np.sqrt(var), 0.0)
            total, squares, count = z.sum(axis=1), (z * z).sum(axis=1), both.sum(axis=1)
            cross = np.concatenate([[0.0], np.cumsum(total ** 2 - squares)])
            pairs = np.concatenate([[0.0], np.cumsum((count - 1).clip(min=0) * squares)])
            self.rho = np.clip(cross / (common_prior_pairs + pairs), 0.0, 0.9)

    def apply(self, t: int, model) -> None:
        """Hand the model the state of every live deal at the close of row t."""
        if self.live[t].any():
            v = self.v_band[t][np.maximum(self.band[t], 0)] * self.stress[t] if self.noise == "by_state" else self.v_pi[t]
            model.set_deals(self.phi0[t].astype(float), self.phia[t].astype(float), self.acq[t],
                            self.kappa[t].astype(float) ** 2 * v, keep_overlay=self.keep_overlay,
                            common=float(self.rho[t]) if self.common and self.noise == "by_state" else 0.0)
        else:
            model.set_deals(None)
