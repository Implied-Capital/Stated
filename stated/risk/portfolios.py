"""Common, seeded test portfolios for comparing risk forecasts."""

from __future__ import annotations

import numpy as np

from .styles import standardize
from .universe import Panel

N_RANDOM, RANDOM_SIDE = 500, 40
BOOKS_PER_GROUP, GROUP_SIDE = 20, 10
TILT_LONGS = 50
SEED = 20261205


class Portfolios:
    def __init__(self, panel: Panel, tilts: list[str] | None = None, seed: int = SEED):
        self.panel, self.seed = panel, seed
        self.groups = sorted(g for g in set(panel.group.tolist()) if g != "unclassified")
        self.sectors = sorted(s for s in set(panel.sector.tolist()) if s != "unclassified")
        self.tilts = list(panel.chars) if tilts is None else list(tilts)
        self.z = {name: standardize(panel.chars[name], panel.cap, panel.member) for name in self.tilts}
        self.has = {name: np.isfinite(panel.chars[name]) for name in self.tilts}
        months = panel.dates.astype("datetime64[M]")
        self.month_id = np.concatenate([[0], np.cumsum(months[1:] != months[:-1])])
        self._month, self._random, self._industry = -1, None, None

        self.pairs = []
        order = np.argsort(panel.company, kind="stable")
        comp = panel.company[order]
        for c in np.unique(comp):
            members = order[comp == c]
            if len(members) >= 2:
                self.pairs.append((int(members[0]), int(members[1])))
        self.ids = {
            "random": [f"random:{i}" for i in range(N_RANDOM)],
            "industry": [f"{g}:{i}" for g in self.groups for i in range(BOOKS_PER_GROUP)],
            "tilt": [f"tilt:{name}" for name in self.tilts],
            "benchmark": ["market_cap", "market_equal", "top500_cap"] + [f"sector:{s}" for s in self.sectors]
                         + [f"group:{g}" for g in self.groups],
            "pairs": [f"{panel.tickers[a]}/{panel.tickers[b]}" for a, b in self.pairs],
        }

    def _draw(self, t: int) -> None:
        """Draw the month's random and within-industry books from the day's universe."""
        p = self.panel
        rng = np.random.default_rng([self.seed, int(self.month_id[t])])
        live = p.live(t)
        rand = np.zeros((N_RANDOM, p.S), dtype=np.float32)
        if len(live) >= 2 * RANDOM_SIDE:
            for i in range(N_RANDOM):
                pick = rng.choice(live, size=2 * RANDOM_SIDE, replace=False)
                rand[i, pick[:RANDOM_SIDE]] = 1.0 / RANDOM_SIDE
                rand[i, pick[RANDOM_SIDE:]] = -1.0 / RANDOM_SIDE
        ind = np.zeros((len(self.groups) * BOOKS_PER_GROUP, p.S), dtype=np.float32)
        for gi, g in enumerate(self.groups):
            members = live[p.group[live] == g]
            if len(members) < 2 * GROUP_SIDE:
                continue
            for i in range(BOOKS_PER_GROUP):
                pick = rng.choice(members, size=2 * GROUP_SIDE, replace=False)
                row = gi * BOOKS_PER_GROUP + i
                ind[row, pick[:GROUP_SIDE]] = 1.0 / GROUP_SIDE
                ind[row, pick[GROUP_SIDE:]] = -1.0 / GROUP_SIDE
        self._random, self._industry, self._month = rand, ind, int(self.month_id[t])

    def weights(self, t: int, idx: np.ndarray) -> dict[str, np.ndarray]:
        """Weights of every portfolio over the securities `idx`, one matrix per family.

        A row of zeros means the portfolio does not exist on this date.
        """
        p = self.panel
        if self.month_id[t] != self._month:
            self._draw(t)
        out = {"random": self._random[:, idx].astype(float), "industry": self._industry[:, idx].astype(float)}

        n = len(idx)
        tilt = np.zeros((len(self.tilts), n))
        if n > 2 * TILT_LONGS:
            for k, name in enumerate(self.tilts):
                known = self.has[name][t, idx]
                if known.sum() < 4 * TILT_LONGS:
                    continue
                z = np.where(known, self.z[name][t, idx], -np.inf)
                top = np.argsort(-z, kind="stable")[:TILT_LONGS]
                rest = known.copy()
                rest[top] = False
                tilt[k, top] = 1.0 / TILT_LONGS
                tilt[k, rest] = -1.0 / rest.sum()
        out["tilt"] = tilt

        cap = np.nan_to_num(p.cap[t, idx].astype(float), nan=0.0)
        rows = []
        rows.append(cap / cap.sum() if cap.sum() > 0 else np.zeros(n))
        rows.append(np.full(n, 1.0 / n) if n else np.zeros(n))
        top = np.zeros(n)
        big = np.argsort(-cap, kind="stable")[:500]
        top[big] = cap[big]
        rows.append(top / top.sum() if top.sum() > 0 else top)
        for labels, names in ((p.sector[idx], self.sectors), (p.group[idx], self.groups)):
            for name in names:
                w = np.where(labels == name, cap, 0.0)
                rows.append(w / w.sum() if (w > 0).sum() >= 5 else np.zeros(n))
        out["benchmark"] = np.array(rows)

        pos = np.full(p.S, -1)
        pos[idx] = np.arange(n)
        pairs = np.zeros((len(self.pairs), n))
        for k, (a, b) in enumerate(self.pairs):
            if pos[a] >= 0 and pos[b] >= 0:
                pairs[k, pos[a]], pairs[k, pos[b]] = 1.0, -1.0
        out["pairs"] = pairs
        return out
