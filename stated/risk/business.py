"""Business mix as it became available at each close."""

from __future__ import annotations

from bisect import bisect_left
import json

import numpy as np


class BusinessMix:
    """Revenue shares by line for every security, as they stood at each row of the panel."""

    def __init__(self, panel, keys, events, *, blend=0.5):
        """Events are (first eligible close index, security index, revenue vector)."""
        self.panel, self.keys, self.blend = panel, tuple(keys), float(blend)
        if not 0 < self.blend <= 1 or not self.keys or len(set(self.keys)) != len(self.keys):
            raise ValueError("choose distinct business lines and a blend in (0, 1]")
        self.events = []
        self.sources = {}
        self.closes = None
        seen = set()
        for row, col, shares in events:
            v = np.asarray(shares, dtype=np.float32)
            if not (0 <= row < panel.T and 0 <= col < panel.S) or (row, col) in seen:
                raise ValueError("supply a single reading per security and close")
            if v.shape != (len(self.keys),) or not np.isfinite(v).all() or v.min() < 0 or not 0 < v.sum() <= 1.005:
                raise ValueError("invalid revenue allocation")
            seen.add((row, col))
            self.events.append((row, col, v / v.sum()))
        self.events.sort(key=lambda event: event[0])
        self.fallback = np.zeros((panel.S, len(self.keys)), dtype=np.float32)
        self._reset()

    @classmethod
    def from_store(cls, store, panel, closes, lines=None, *, blend=0.5):
        """Read each complete disclosure once. By default use all business_mix lines by CIK."""
        from ..analytics.exposures import ExposureSpec, _validate
        from ..features.imported import _entities, _stamp

        closes = tuple(closes)
        if lines is None:
            definition = store.read_feature("business_mix")
            lines = {key: ExposureSpec(definition.id, identity="cik", member=key)
                     for key in definition.categories}
        if (not closes or len(closes) != panel.T or not lines or
                any(not spec.member or spec.scale != 1 for spec in lines.values()) or
                len({(s.feature, s.identity, s.by) for s in lines.values()}) != 1 or
                len(set(lines.values())) != len(lines)):
            raise ValueError("give each close and distinct unscaled members of one feature")
        first = next(iter(lines.values()))
        definition = store.read_feature(first.feature)
        for spec in lines.values():
            _validate(spec, definition)
        dates, moments = zip(*(_stamp(close) for close in closes))
        if (None in moments or any(a >= b for a, b in zip(dates, dates[1:])) or
                dates != tuple(map(str, panel.dates.astype("datetime64[D]")))):
            raise ValueError("give an increasing timestamp on each trading date")
        if store.as_of and dates[-1] > store.as_of:
            raise ValueError("decision after the store cutoff")
        entities = _entities(store, [first.identity])
        columns = {}
        keys = panel.company if first.by == "issuer_id" else panel.sec_ids
        for j, key in enumerate(keys):
            matches = [(subject, day) for subject, day in entities.get((str(key),), ()) if day <= dates[-1]]
            if len(matches) > 1:
                raise ValueError("ambiguous issuer or security identity")
            for subject, visible in matches:
                columns.setdefault(subject, []).append((j, bisect_left(dates, visible)))

        # Several past disclosures can first be visible together at the start of the panel.
        # Apply the same blending rule as on distinct dates, preserving disclosure order.
        values, sources = {}, {}
        for subject, t, vector, ids in cls._disclosures(store, definition, lines, columns, dates, moments):
            for j, visible in columns[subject]:
                key = max(t, visible), j
                values[key] = vector if key not in values else blend * vector + (1 - blend) * values[key]
                sources[key] = ids
        mix = cls(panel, lines, ((t, j, v) for (t, j), v in values.items()), blend=blend)
        mix.sources, mix.closes = sources, closes
        return mix

    @staticmethod
    def _disclosures(store, definition, lines, columns, dates, moments):
        from ..features import _available, _values
        from ..analytics.market import _before
        from ..features.relationships import _members

        selected = {s.member: (i, name) for i, (name, s) in enumerate(lines.items())}
        for subject, _, head, day, encoded in _values(store, definition.id):
            if subject not in columns or day > dates[-1] or json.loads(encoded).get("value") != 1:
                continue
            known = _available(store, store._record_key(head), day)
            if not known:
                continue
            t = bisect_left(dates, max(day, known[:10]))
            if t < len(dates) and not _before(known, moments[t]):
                t += 1
            if t == len(dates):
                continue
            vector, ids = np.zeros(len(lines), dtype=np.float32), {}
            for item in _members(store, definition.id, store._record_key(subject), as_of=day):
                if item["member"] in selected:
                    i, name = selected[item["member"]]
                    vector[i], ids[name] = item["value"], item["id"]
            if not .995 <= vector.sum() <= 1.005 or (vector < 0).any():
                raise ValueError("select a complete revenue allocation")
            yield subject, t, vector / vector.sum(), ids

    def _reset(self) -> None:
        self.cur = self.fallback.copy()
        self.has_record = np.zeros(self.panel.S, dtype=bool)
        self.evidence = {}
        self.ptr, self.t = 0, -1
        self._common, self._changed = None, set()
        self._close = (None, -1, None)
        self.version = 0

    def at(self, t: int) -> np.ndarray:
        """(S, n_lines) shares in force at the close of row t. Rows are visited in order within a run."""
        if t < self.t:
            self._reset()
        while self.ptr < len(self.events) and self.events[self.ptr][0] <= t:
            row, s, v = self.events[self.ptr]
            if (row, s) in self.sources:
                self.evidence[s] = self.sources[row, s]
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
