"""Choose announcement and pending-target reports from dated filing metadata."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pandas as pd

from ..base_release.acquisition_filings import FORMS
from .acquisitions import EASTERN, first_close, segments

ANNOUNCE = {"1.01", "7.01", "8.01"}
FOLLOW = {"1.01", "1.02"}


@dataclass(frozen=True)
class Filing:
    """One SEC filing. Supply an aware acceptance time, or filing midnight ET for a missing time."""

    cik: str
    accession: str
    form: str
    when: datetime
    items: frozenset[str] = frozenset()

    @property
    def day(self):
        if self.when.tzinfo is None:
            raise ValueError("expected an aware SEC filing time")
        return self.when.astimezone(EASTERN).date()


@dataclass(frozen=True)
class Candidate:
    key: str
    documents: tuple[str, ...]
    trigger: Filing | None

    def selection(self):
        if self.trigger is None:
            return {}
        filing = self.trigger
        return {"trigger": {"form": filing.form, "accession": filing.accession,
                            "published": filing.when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}}


def _documents(reports, catalog):
    return tuple(dict.fromkeys(doc for r in reports for doc in catalog.get(r.accession, ())))


def announcements(filings, catalog, membership):
    """Yield initial reports. Map each CIK to its first and last membership dates, accessions to document IDs.

    Include 121 calendar days of earlier filings for the quiet periods and the following day
    for matching 8-Ks. Filter output dates only after selection.
    """
    marks, reports = defaultdict(list), defaultdict(list)
    for f in filings:
        if f.cik in membership:
            if f.form in FORMS:
                marks[f.cik, f.day].append(f)
            elif f.form == "8-K" and ANNOUNCE.intersection(f.items):
                reports[f.cik, f.day].append(f)
    strong, any_match = {}, {}
    for (cik, day), forms in sorted(marks.items()):
        nearby = [r for d in (-1, 0, 1) for r in reports.get((cik, day + timedelta(days=d)), ())]
        if not nearby:
            continue
        fresh = ((cik not in strong or (day - strong[cik]).days > 120)
                 and (cik not in any_match or (day - any_match[cik]).days > 20))
        # A suppressed match still restarts the clock, even outside membership or without text.
        any_match[cik] = day
        if any(f.form != "DEFA14A" for f in forms) or any("1.01" in r.items for r in nearby):
            strong[cik] = day
        first, last = membership[cik]
        trigger = min(forms, key=lambda f: (f.when, f.accession))
        lo, hi = (datetime.combine(d, datetime.min.time(), EASTERN) for d in (first, last))
        if fresh and lo - timedelta(days=5) <= trigger.when <= hi + timedelta(days=5):
            docs = _documents(nearby, catalog)
            if docs:
                yield Candidate(f"{cik}_{day:%Y%m%d}", docs, trigger)


def target_windows(events, dates):
    """Trading rows for signed target agreements, given the readings known so far."""
    for cik, group in events.groupby("cik"):
        group = group.sort_values("accepted", kind="stable")
        rows = [first_close(dates, stamp) for stamp in group.accepted]
        for s in segments(group, rows, len(dates), 500, ("agreement",), True):
            yield cik, s["start"], s["stop"]


def followups(filings, catalog, dates, windows, announcements_seen):
    """Yield later target reports strictly inside a pending window, once per filer and Eastern day.

    Supply (CIK, start row, end row) from target_windows or the risk panel's security episodes.
    Pass only reports with known acceptance times. Exclude days already read as announcements.
    """
    pending, groups = defaultdict(list), defaultdict(list)
    for cik, start, end in windows:
        pending[cik].append((start, end))
    for f in filings:
        if f.cik in pending and f.form == "8-K" and FOLLOW.intersection(f.items):
            key = f"{f.cik}_{f.day:%Y%m%d}"
            row = first_close(dates, pd.Timestamp(f.when))
            if key not in announcements_seen and any(a < row < b for a, b in pending[f.cik]):
                groups[key].append(f)
    for key, reports in sorted(groups.items()):
        docs = _documents(reports, catalog)
        if docs:
            yield Candidate(key + "f", docs, None)
