"""Market, industry and capitalization-neutral style exposures."""

from __future__ import annotations

import numpy as np

from .universe import Panel


def standardize(raw: np.ndarray, cap: np.ndarray, member: np.ndarray, clip: float = 3.0) -> np.ndarray:
    """Winsorize and standardize each row across the day's members (spec, "Quantities").

    Values are capped at `clip` robust standard deviations from the median, the
    capitalization-weighted mean is removed so the market portfolio is neutral to
    the column, and the result is divided by the equal-weighted standard
    deviation. A missing value becomes 0, the market's own exposure.
    """
    x = np.where(member & np.isfinite(raw), raw, np.nan).astype(float)
    with np.errstate(invalid="ignore", all="ignore"):
        med = np.nanmedian(x, axis=1, keepdims=True)
        mad = 1.4826 * np.nanmedian(np.abs(x - med), axis=1, keepdims=True)
        sd0 = np.nanstd(x, axis=1, keepdims=True)
        scale = np.where(mad > 0, mad, sd0)
        x = np.clip(x, med - clip * scale, med + clip * scale)
        w = np.where(np.isfinite(x) & np.isfinite(cap), cap, 0.0)
        mu = np.nansum(w * np.nan_to_num(x), axis=1, keepdims=True) / np.maximum(w.sum(axis=1, keepdims=True), 1e-300)
        sd = np.nanstd(x, axis=1, keepdims=True)
        z = (x - mu) / np.where(sd > 0, sd, np.nan)
    return np.nan_to_num(z, nan=0.0).astype(np.float32)


def tail_columns(z: dict[str, np.ndarray], names: list[str], knot: float, cap: np.ndarray, t: int, idx: np.ndarray) -> np.ndarray:
    """Two one-sided columns per named style: how far a stock's standardized value lies beyond the
    knot on the high side and on the low side, each centred on its capitalization-weighted mean so
    the market column keeps its meaning."""
    w = cap / cap.sum()
    out = []
    for name in names:
        v = z[name][t, idx].astype(float)
        hi, lo = np.maximum(v - knot, 0.0), np.maximum(-v - knot, 0.0)
        out += [hi - w @ hi, lo - w @ lo]
    return np.stack(out, axis=1)


class StandardExposures:
    """Market, one column per industry, and standardized style characteristics."""

    def __init__(self, panel: Panel, styles: list[str] | None = None, industries: bool = True,
                 level: str = "industry", tails: list[str] | None = None, knot: float = 1.0):
        """`tails` names styles that also get two one-sided columns: how far a stock's standardized
        value lies beyond `knot` on the high side and on the low side. They let the stocks at the
        extremes of a characteristic move together more than a straight line allows."""
        self.panel = panel
        self.styles = list(panel.chars) if styles is None else list(styles)
        self.tails, self.knot = list(tails or []), float(knot)
        labels = getattr(panel, level)
        self.industry_names = sorted(set(labels.tolist())) if industries else []
        self.onehot = np.stack([(labels == name) for name in self.industry_names], axis=1).astype(float) \
            if industries else np.zeros((panel.S, 0))
        self.z = {name: standardize(panel.chars[name], panel.cap, panel.member) for name in self.styles}
        self.names = ["market"] + [f"ind:{n}" for n in self.industry_names] + [f"style:{n}" for n in self.styles]
        self.blocks = ["market"] + ["industry"] * len(self.industry_names) + ["style"] * len(self.styles)

        sector_of = {}
        for name in self.industry_names:
            values, counts = np.unique(panel.sector[labels == name], return_counts=True)
            sector_of[name] = values[counts.argmax()]
        self.peer_parents = [f"sector:{sector_of[n[4:]]}" if n.startswith("ind:") else n for n in self.names]
        for n in self.tails:
            self.names += [f"tail:{n}:high", f"tail:{n}:low"]
            self.blocks += ["tail", "tail"]
            self.peer_parents += [f"tail:{n}:high", f"tail:{n}:low"]

    def at(self, t: int) -> tuple[np.ndarray, np.ndarray]:
        idx = self.panel.live(t)
        cols = [np.ones((len(idx), 1)), self.onehot[idx]]
        if self.styles:
            cols.append(np.stack([self.z[name][t, idx] for name in self.styles], axis=1).astype(float))
        if self.tails:
            cols.append(tail_columns(self.z, self.tails, self.knot, self.panel.cap[t, idx], t, idx))
        return idx, np.concatenate(cols, axis=1)
