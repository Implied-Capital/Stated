"""Industry membership from classification codes and weighted business lines."""

from __future__ import annotations

import numpy as np

from .business import BusinessMix


class GradedExposures:
    def __init__(self, base, mix: BusinessMix, weight: float = 1.0, map: str = "majority", shuffled: str | None = None,
                 refresh: int = 21, floor: float = 0.0, seed: int = 0):
        """`base` is the StandardExposures the row would otherwise use. `floor` is the smallest share of
        revenue outside a company's own code that moves anything: below it the company keeps its code."""
        self.base, self.panel = base, base.panel
        self.names, self.blocks, self.peer_parents = base.names, base.blocks, base.peer_parents
        self.weight, self.map, self.refresh, self.floor = float(weight), map, int(refresh), float(floor)
        self.mix = mix
        self.cols = np.nonzero(np.array(self.blocks) == "industry")[0]
        self.onehot = base.onehot
        self.perm = np.arange(self.panel.S)
        if shuffled:
            labels = getattr(self.panel, shuffled)
            rng = np.random.default_rng(seed)
            for name in np.unique(labels):
                members = np.nonzero(labels == name)[0]
                self.perm[members] = rng.permutation(members)
        first = {}
        for j, c in enumerate(self.panel.company):
            first.setdefault(c, j)
        self.one_class = np.zeros(self.panel.S, dtype=bool)
        self.one_class[list(first.values())] = True
        self._row, self._M = -10**9, None
        self.moved: list[float] = []

    def line_map(self, t: int) -> np.ndarray:
        """(lines, industries): where each business line's revenue is counted. Rows sum to one, or to zero
        for a line that no company with a record sells."""
        b = self.mix.at(t).astype(float)
        use = self.mix.has_record & self.panel.member[t] & self.one_class
        W = b[use].T @ self.onehot[use]
        total = W.sum(axis=1, keepdims=True)
        if self.map == "soft":
            return np.divide(W, total, out=np.zeros_like(W), where=total > 0)
        M = np.zeros_like(W)
        M[np.arange(len(W)), W.argmax(axis=1)] = 1.0
        return M * (total > 0)

    def shares(self, t: int) -> np.ndarray:
        """(S, industries) each security's revenue shares by industry at the close of row t; the code's
        own column where it has no record."""
        if self._M is None or t - self._row >= self.refresh or t < self._row:
            self._M, self._row = self.line_map(t), t
        b = self.mix.at(t).astype(float)
        have = self.mix.has_record
        g = b[self.perm] @ self._M
        have = have[self.perm] & (g.sum(axis=1) > 0.5)
        g = g / np.maximum(g.sum(axis=1, keepdims=True), 1e-12)
        own = (g * self.onehot).sum(axis=1)
        have &= (1.0 - own) >= self.floor
        return np.where(have[:, None], g, self.onehot)

    def at(self, t: int) -> tuple[np.ndarray, np.ndarray]:
        idx, X = self.base.at(t)
        if self.weight == 0.0:
            return idx, X
        fresh = self._M is None or t - self._row >= self.refresh
        g = self.shares(t)[idx]
        X = X.copy()
        X[:, self.cols] = (1.0 - self.weight) * self.onehot[idx] + self.weight * g
        if fresh:
            self.moved.append(float(np.mean(np.abs(g - self.onehot[idx]).sum(axis=1) > 0.2)))
        return idx, X
