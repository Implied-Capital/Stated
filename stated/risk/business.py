from __future__ import annotations

import numpy as np
class BusinessMix:
    """Revenue shares by line for every security, as they stood at each row of the panel."""
    def _reset(self) -> None:
        self.cur = self.fallback.copy()
        self.has_record = np.zeros(self.panel.S, dtype=bool)
        self.ptr, self.t = 0, -1
        self._common, self._changed = None, set()
        self._close = (None, -1, None)
        self.version = 0

    def at(self, t: int) -> np.ndarray:
        """(S, n_lines) shares in force at the close of row t. Rows are visited in order within a run."""
        if t < self.t:
            self._reset()
        while self.ptr < len(self.events) and self.events[self.ptr][0] <= t:
            _, s, v = self.events[self.ptr]
            if self.has_record[s] and self.blend < 1.0:
                self.cur[s] = self.blend * v + (1.0 - self.blend) * self.cur[s]
            else:
                self.cur[s] = v
            self.has_record[s] = True
            self._changed.add(s)
            self.version += 1
            self.ptr += 1
        self.t = t
        return self.cur

    def main_line(self, t: int) -> np.ndarray:
        """Each security's largest line at the close of row t, as a column number, and -1 for a security
        with no record of its own yet (the fallback mix says what its industry does, not what it does)."""
        out = self.at(t).argmax(axis=1)
        return np.where(self.has_record, out, -1)

    def overlap(self, t: int) -> np.ndarray:
        """(S, S) share of sales each pair of securities has in common at the close of row t: the sum over
        the business lines of the smaller of the two shares. It is 1 for two securities with the same mix
        and 0 for two with no line in common, or where either has no record of its own yet. The matrix is
        kept between calls and only the securities with a new record are worked out again."""
        cur = self.at(t)
        have = np.nonzero(self.has_record)[0]
        if self._common is None:
            self._common = np.zeros((self.panel.S, self.panel.S), dtype=np.float32)
            todo = have
        else:
            todo = np.array(sorted(self._changed), dtype=int)
        m = cur[have]
        for a in range(0, len(todo), 64):
            rows = todo[a:a + 64]
            part = np.minimum(cur[rows][:, None, :], m[None, :, :]).sum(axis=2)
            self._common[np.ix_(rows, have)] = part
            self._common[np.ix_(have, rows)] = part.T
        self._changed.clear()
        return self._common

    def closeness(self, t: int, full_at: float = 1.0) -> np.ndarray:
        """(S, S) how close the record says each pair of securities is at the close of row t, between 0 and
        1: the share of sales the two have in common, as a share of `full_at`, and 1 above that."""
        common = self.overlap(t)
        if self._close[0] != full_at or self._close[1] != self.version:
            self._close = (full_at, self.version, np.clip(common / full_at, 0.0, 1.0))
        return self._close[2]
