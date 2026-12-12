"""Caller-supplied arrays, indexed by trading close then security."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Panel:
    dates: np.ndarray
    sec_ids: np.ndarray
    tickers: np.ndarray
    company: np.ndarray
    ret: np.ndarray
    member: np.ndarray
    cap: np.ndarray
    industry: np.ndarray
    group: np.ndarray
    sector: np.ndarray
    chars: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def T(self) -> int:
        return len(self.dates)

    @property
    def S(self) -> int:
        return len(self.sec_ids)

    def live(self, t: int) -> np.ndarray:
        """Positions of the securities a forecast made at the close of t covers."""
        return np.nonzero(self.member[t])[0]

    def date_index(self, date) -> int:
        return int(np.searchsorted(self.dates, np.datetime64(date, "D")))
