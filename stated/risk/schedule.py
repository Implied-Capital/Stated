"""Announcement probabilities using past releases and dated notices supplied by the caller."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd
from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
                                    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday)
from scipy.optimize import minimize


MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = re.compile(rf"\b(?P<month>{MONTH})\.?\s+(?P<day>\d{{1,2}})(?:\s*(?:st|nd|rd|th))?\b(?:,?\s+(?P<year>20\d\d)\b)?", flags=re.I)

PERIOD_END = re.compile(r"\b(?:ended|ending|ends|as\s+of|dated|since|through)\s+(?:on\s+)?$", flags=re.I)
FUTURE = r"(?:will|to|plans?\s+to|expects?\s+to|intends?\s+to|is\s+scheduled\s+to|are\s+scheduled\s+to|scheduled\s+to|will\s+be)"
RELEASE = re.compile(rf"\b{FUTURE}\s+(?:\w+\s+){{0,2}}?(?P<verb>report|release|announce|issue|publish|reporting|releasing|announcing|issuing|released|reported|announced|issued|published)\b", flags=re.I)
CALL = re.compile(rf"\b{FUTURE}\s+(?:\w+\s+){{0,2}}?(?P<verb>host|hold|conduct|hosting|holding|conducting|webcast|held|hosted|conducted)\b", flags=re.I)
RESULTS = re.compile(r"\bresults\b|\bearnings\b", flags=re.I)
CALL_WORD = re.compile(r"\bconference\s+call\b|\bwebcast\b|\bearnings\s+call\b|\binvestor\s+call\b|\bteleconference\b", flags=re.I)
OTHER_EVENT = re.compile(r"\bannual\s+meeting\b|\bspecial\s+meeting\b|\binvestor\s+day\b|\banalyst\s+day\b|\bdividend\b|\brecord\s+date\b|\btender\s+offer\b|\bexchange\s+offer\b"
                         r"|\btop-?line\s+(?:results|data)\b|\bclinical\b|\btrial\b|\bstudy\b|\bvote\b|\bvoting\b|\bpresent(?:ing)?\s+at\b", flags=re.I)
AFTER = re.compile(r"\bafter\s+(?:the\s+)?(?:\w+\s+){0,3}?(?:close|closes|closing|market|markets)\b|\bfollowing\s+the\s+close\b|\bpost-?market\b|\bafter-?hours\b", flags=re.I)
BEFORE = re.compile(r"\b(?:before|prior\s+to|ahead\s+of)\s+(?:the\s+)?(?:\w+\s+){0,3}?(?:open|opens|opening|market|markets|bell)\b|\bpre-?market\b", flags=re.I)
CLOCK = re.compile(r"\b(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)\s*(?:\(?\s*(?P<zone>E[SD]?T|Eastern|C[SD]?T|Central|M[SD]?T|Mountain|P[SD]?T|Pacific))?", flags=re.I)
ZONE = {"e": 0, "c": 1, "m": 2, "p": 3}
REACH_BACK, REACH_AHEAD = 140, 260
STRICT_REACH = 130

NOT_QUARTERLY = re.compile(rf"\b{MONTH}\s+(?:\w+\s+)?results\b|\bsales\s+results\b|\bholiday\b|\bmonthly\b|\btraffic\b|\bfinancial\s+update\b", flags=re.I)
FAR = 100


WEEKDAYS = {d: i for i, d in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])}
WEEKDAY_BEFORE = re.compile(r"\b(?P<wd>Mon|Tues?|Wed(?:nes)?|Thur?s?|Fri|Sat(?:ur)?|Sun)(?:day)?\.?,?\s+$", flags=re.I)
INTRODUCED = re.compile(r"\b(?:on|for|of|is|be)\s+(?:the\s+(?:morning|afternoon|evening)\s+of\s+)?$", flags=re.I)

DATELINE_AFTER = re.compile(r"^\s*\)?\s*(?:[-\u2013\u2014]+|/\s*PR|\(\s*(?:BUSINESS|GLOBE))", flags=re.I)
SENTENCE = re.compile(r"(?<=[a-z0-9)])\.\s+(?=[A-Z])")


def _day(m: re.Match, filed: pd.Timestamp, weekday: int | None, far: int = FAR) -> pd.Timestamp | None:
    """The calendar day a matched date names: its own year when it gives one, else the first such day after
    the notice was published. The day of publication itself is refused: it is the date a release carries at
    its head, not a day it announces. A day that is not the weekday written before it is refused."""
    month, day = MONTHS[m.group("month")[:3].lower()], int(m.group("day"))
    for year in ([int(m.group("year"))] if m.group("year") else [filed.year, filed.year + 1]):
        try:
            d = pd.Timestamp(year=year, month=month, day=day)
        except ValueError:
            return None
        if filed.normalize() < d <= filed.normalize() + pd.Timedelta(days=far):
            return d if weekday is None or d.weekday() == weekday else None
    return None


def _eastern_hour(text: str) -> float | None:
    """The first time of day a stretch of text gives, as an Eastern hour. A time with no zone is read as Eastern."""
    best = None
    for m in CLOCK.finditer(text):
        h = int(m.group("h")) % 12 + (12 if m.group("ap").lower().startswith("p") else 0) + int(m.group("m") or 0) / 60.0
        zone = (m.group("zone") or "e")[0].lower()
        hour = h + ZONE[zone]
        if m.group("zone") and zone == "e":
            return hour
        best = hour if best is None else best
    return best


def read_notice(passage: str, filed: pd.Timestamp, far: int = FAR, strict: bool = False) -> dict | None:
    """The day a passage says results will be reported, or None when it schedules no such thing.

    Returns the day named, the kind of statement ("release" when the passage says when results come out, "call"
    when it only says when they are discussed), and when in the day: "before" the open, "after" the close, or
    None when the passage does not say. For a call the time of day comes from the hour of the call.

    `far` is how many days ahead the day may lie. With `strict` the day has to follow the verb closely and in
    the same sentence, the word results or earnings has to stand in that sentence, and the sentence must not
    be about a month's results or a sales update: in a short notice the whole text is about the quarter's
    results, and in a long release a word a little further on may belong to something else.
    """
    found = []
    for kind, pattern in (("release", RELEASE), ("call", CALL)):
        for v in pattern.finditer(passage):
            hi = min(v.end() + REACH_AHEAD, len(passage))
            ahead = passage[v.start():hi]

            back = SENTENCE.split(passage[max(v.start() - REACH_BACK, 0):v.start()])[-1]
            subject = ahead if kind == "call" else back + ahead
            if not RESULTS.search(subject) or (kind == "call" and not CALL_WORD.search(back + ahead)):
                continue
            if OTHER_EVENT.search(passage[max(v.start() - 60, 0):hi]):
                continue
            days = []
            for m in DATE.finditer(passage, v.start(), hi):
                before = passage[max(m.start() - 40, 0):m.start()]
                if PERIOD_END.search(before) or DATELINE_AFTER.search(passage[m.end():m.end() + 16]):
                    continue
                wd = WEEKDAY_BEFORE.search(before)
                day = _day(m, filed, WEEKDAYS[wd.group("wd")[:3].lower()] if wd else None, far)
                if day is not None:
                    introduced = bool(wd) or bool(INTRODUCED.search(before))
                    days.append((not introduced, m.start(), day, m))
            if not days:
                continue
            _, _, day, m = min(days, key=lambda d: d[:2])
            if strict:
                between = passage[v.end():m.start()]
                said = back + passage[v.start():m.end()] + SENTENCE.split(passage[m.end() - 1:m.end() + 80])[0]
                if len(between) > STRICT_REACH or SENTENCE.search(between) or not RESULTS.search(said) or NOT_QUARTERLY.search(said):
                    continue

                if DATE.search(passage[m.end():m.end() + 16]) or DATE.search(passage[max(m.start() - 16, 0):m.start()]) or re.search(r"\bweek\s+of\s+$", between, flags=re.I):
                    continue
            near = passage[max(v.start() - 20, 0):min(m.end() + 90, len(passage))]
            when = "after" if AFTER.search(near) else "before" if BEFORE.search(near) else None
            if kind == "call":
                hour = _eastern_hour(passage[m.start():min(m.end() + 120, len(passage))]) or _eastern_hour(passage[v.start():m.start()])
                when = None if hour is None else "after" if hour >= 16.0 else "before"
            sure = bool(m.group("year")) or bool(WEEKDAY_BEFORE.search(passage[max(m.start() - 40, 0):m.start()]))
            found.append({"day": day, "kind": kind, "when": when, "at": v.start(), "sure": sure})
    if not found:
        return None

    found.sort(key=lambda f: (f["kind"] != "release", not f["sure"], f["at"]))
    best = {k: found[0][k] for k in ("day", "kind", "when")}
    if best["when"] is None:
        again = [f["when"] for f in found if f["day"] == best["day"] and f["when"] is not None]
        best["when"] = again[0] if again else None
    return best


LATER, FAR_LATER = 15, 125


def read_later(passage: str, filed: pd.Timestamp) -> dict | None:
    hit = read_notice(passage, filed, far=FAR_LATER, strict=True)
    if hit is None or hit["kind"] != "release" or (hit["day"] - filed.normalize()).days < LATER:
        return None
    return hit


QUARTER_ROW = re.compile(
    r"\b(?:(?:first|second|third|fourth|1st|2nd|3rd|4th)[\s-]+quarter|Q[1-4]|[1-4]Q(?:\s?(?:20)?\d\d)?)\b[^.;]{0,60}?"
    r"(?:\b(?P<wd>Mon|Tues?|Wed(?:nes)?|Thur?s?|Fri)(?:day)?\.?,?\s+)?"
    rf"\b(?P<month>{MONTH})\.?\s+(?P<day>\d{{1,2}})(?:\s*(?:st|nd|rd|th))?\b(?:,?\s+(?P<year>20\d\d)\b)?", flags=re.I)

RELEASE_DAYS = re.compile(r"\b(?:earnings|results)\s+(?:release|announcement|reporting)\s+dates?\b|\bdates\s+(?:noted|listed)\s+above\b"
                          r"|\b(?:report|release|issue)\w*\b.{0,120}?\bon\s+the\s+following\s+dates\b", flags=re.I)
AT_THE_CLOSE = re.compile(r"\bat\s+(?:the\s+)?close\s+of\s+(?:the\s+)?(?:market|trading)\b", flags=re.I)
APART, CALENDAR_FAR = 40, 1100


def read_calendar(passage: str, filed: pd.Timestamp) -> list[dict]:
    if not RESULTS.search(passage):
        return []
    start = filed.normalize()
    rows = {}
    for m in QUARTER_ROW.finditer(passage):
        if not (m.group("wd") or m.group("year")) or OTHER_EVENT.search(m.group(0)) or NOT_QUARTERLY.search(m.group(0)):
            continue
        if not m.group("wd") and PERIOD_END.search(passage[max(m.start("month") - 40, 0):m.start("month")]):
            continue
        month, day = MONTHS[m.group("month")[:3].lower()], int(m.group("day"))
        weekday = WEEKDAYS[m.group("wd")[:3].lower()] if m.group("wd") else None
        for year in ([int(m.group("year"))] if m.group("year") else range(start.year, start.year + 4)):
            try:
                d = pd.Timestamp(year=year, month=month, day=day)
            except ValueError:
                continue
            if start < d <= start + pd.Timedelta(days=CALENDAR_FAR) and weekday in (None, d.weekday()):
                rows.setdefault(d, m)
                break
    days = sorted(rows)
    if len(days) < 2 or min((b - a).days for a, b in zip(days, days[1:])) < APART:
        return []
    kind = "release" if RELEASE_DAYS.search(passage) else "call"
    after, before = bool(AFTER.search(passage) or AT_THE_CLOSE.search(passage)), bool(BEFORE.search(passage))
    said = "after" if after and not before else "before" if before and not after else None
    out = []
    for d in days:
        hour = _eastern_hour(passage[rows[d].end():rows[d].end() + 60])
        out.append({"day": d, "kind": kind, "when": said or (None if hour is None else "after" if hour >= 16.0 else "before")})
    return out


def read_page(reading: dict) -> dict | None:
    if not reading["results_event"]:
        return None
    cik, stamp, day = reading["key"].split(":")
    made = pd.to_datetime(stamp, format="%Y%m%d%H%M%S", utc=True).tz_convert("America/New_York").tz_localize(None)
    hour = None if reading["time"] is None else int(reading["time"][:2]) + int(reading["time"][3:]) / 60.0
    return {"cik": cik, "accepted_et": made, "accession": f"ir:{cik}:{stamp}", "day": pd.Timestamp(day),
            "kind": "call" if reading["kind"] == "call" else "release",
            "when": None if hour is None else "after" if hour >= 16.0 else "before"}


class _Exchange(AbstractHolidayCalendar):
    """New York Stock Exchange holidays. A New Year's Day that falls on a Saturday is not observed."""
    rules = [
        Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-06-19", observance=nearest_workday),
        Holiday("Independence", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


CLOSED = ["2018-12-05", "2025-01-09"]
FIRST_DAY, LAST_DAY = "2015-01-01", "2028-12-31"


@lru_cache(maxsize=1)
def trading_days() -> pd.DatetimeIndex:
    """Exchange calendar used for both pre-panel history and future scheduled dates."""
    days = pd.bdate_range(FIRST_DAY, LAST_DAY)
    return days[~days.isin(_Exchange().holidays(FIRST_DAY, LAST_DAY)) & ~days.isin(pd.to_datetime(CLOSED))]


@lru_cache(maxsize=1)
def _ordinals() -> np.ndarray:
    return np.array([d.toordinal() for d in trading_days()])


def row_from(ordinal) -> np.ndarray:
    """Row of the first trading day on or after each calendar day, given as proleptic ordinals."""
    return np.searchsorted(_ordinals(), ordinal, side="left")


WINDOW = 15
OFFSETS = np.arange(-WINDOW, WINDOW + 1)
RULES = ["same_date", "nth_weekday", "quarter", "two_years"]
FEATURES = ["own_offset", "last_offset"] + RULES + ["own_anchor"] + [f"own_{r}" for r in RULES] + ["weekday"]
MEMORY = 12
QUARTER_WINDOW = 25
EARLIEST = 20


STANDING_FAR = 90
QUARTER = 63


def _nth_weekday_next_year(ordinal: int) -> int:
    """The same weekday in the same week of the same month, a year on: the fourth Thursday of April again."""
    d = date.fromordinal(ordinal)
    first = date(d.year + 1, d.month, 1)
    c = first.toordinal() + (d.weekday() - first.weekday()) % 7 + 7 * ((d.day - 1) // 7)
    return c - 7 if date.fromordinal(c).month != d.month else c


def _same_date_next_year(ordinal: int) -> int:
    d = date.fromordinal(ordinal)
    return date(d.year + 1, d.month, 28 if (d.month, d.day) == (2, 29) else d.day).toordinal()


@dataclass
class Targets:
    """One row per announcement to be predicted, in the order companies and then time. Everything here but
    `actual` is known the moment the company's previous announcement has been made."""
    cik: np.ndarray
    made: np.ndarray
    anchor: np.ndarray
    yearly: np.ndarray
    actual: np.ndarray
    X: np.ndarray


def targets(ann: pd.DataFrame, by: str = "cik") -> Targets:
    """The prediction problem for every announcement after a unit's first, and for the one after its last. A unit
    is a company (`by="cik"`) or a security (`by="unit"`, from `security_rows`)."""
    ords = _ordinals()
    out = {k: [] for k in ("cik", "made", "anchor", "yearly", "actual")}
    feats = []
    wd_of = np.array([d.weekday() for d in trading_days()])
    for cik, g in ann.groupby(by, sort=True):
        rows = np.sort(g.row.to_numpy())
        day = ords[rows]
        offs: list[int] = []
        hits = {r: [] for r in ["anchor"] + RULES}
        for k in range(1, len(rows) + 1):
            expect = day[k - 1] + 91
            past = day[:k]
            j = int(np.argmin(np.abs(past - (expect - 364))))
            yearly = abs(int(past[j]) - (expect - 364)) <= 30
            x = np.zeros((len(OFFSETS), len(FEATURES)))
            if yearly:
                anchor = int(row_from(past[j] + 364))
                j2 = int(np.argmin(np.abs(past - (expect - 728))))
                rule_row = {
                    "same_date": int(row_from(_same_date_next_year(int(past[j])))),
                    "nth_weekday": int(row_from(_nth_weekday_next_year(int(past[j])))),
                    "quarter": int(row_from(expect)),
                    "two_years": int(row_from(past[j2] + 728)) if abs(int(past[j2]) - (expect - 728)) <= 35 else -10**6,
                }
                n = len(offs[-MEMORY:])
                for o in offs[-MEMORY:]:
                    if abs(o) <= WINDOW:
                        x[o + WINDOW, 0] += 1.0 / (n + 2)
                if offs and abs(offs[-1]) <= WINDOW:
                    x[offs[-1] + WINDOW, 1] = 1.0
                x[WINDOW, 6] = sum(hits["anchor"][-MEMORY:]) / (n + 2)
                for i, r in enumerate(RULES):
                    o = rule_row[r] - anchor
                    if abs(o) <= WINDOW:
                        x[o + WINDOW, 2 + i] = 1.0
                        x[o + WINDOW, 7 + i] = sum(hits[r][-MEMORY:]) / (n + 2)
                seen = wd_of[rows[max(k - MEMORY, 0):k]]
                x[:, 11] = np.array([(seen == wd_of[min(anchor + o, len(wd_of) - 1)]).sum() for o in OFFSETS]) / (len(seen) + 2)
            else:
                anchor = int(row_from(expect))
            actual = int(rows[k]) if k < len(rows) else -1
            if yearly and actual >= 0:
                offs.append(actual - anchor)
                hits["anchor"].append(actual == anchor)
                for r in RULES:
                    hits[r].append(actual == rule_row[r])
            for name, v in (("cik", cik), ("made", int(rows[k - 1])), ("anchor", anchor), ("yearly", yearly), ("actual", actual)):
                out[name].append(v)
            feats.append(x)
    return Targets(X=np.stack(feats).astype(np.float32), **{k: np.array(v) for k, v in out.items()})


@dataclass
class Habit:
    """The fitted rule that turns a target into a probability for each day."""
    intercept: np.ndarray
    beta: np.ndarray
    outside: tuple[float, float]
    quarter: np.ndarray
    quarter_outside: tuple[float, float]
    fitted_to: int
    late: np.ndarray | None = None


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def fit(tg: Targets, upto: int, plain: bool = False, first_stage_only: bool = False) -> Habit:
    """Fit on the announcements made by row `upto`. With `plain` the features are left out, which leaves the
    pooled frequency of each offset: the comparison the features have to beat."""
    done = (tg.actual >= 0) & (tg.actual <= upto)
    off = tg.actual - tg.anchor
    yr = done & tg.yearly
    inside = yr & (np.abs(off) <= WINDOW)
    X, y = tg.X[inside].astype(float), (off[inside] + WINDOW)
    nF = 0 if plain else len(FEATURES)
    free = np.arange(len(OFFSETS)) != WINDOW

    def loss(theta):
        b = np.zeros(len(OFFSETS))
        b[free] = theta[: len(OFFSETS) - 1]
        z = b[None, :] + (X[:, :, :nF] @ theta[len(OFFSETS) - 1:] if nF else np.zeros((len(y), 1)))
        p = _softmax(z)
        g = p.copy()
        g[np.arange(len(y)), y] -= 1.0
        grad_b = g.sum(axis=0)[free]
        grad_w = np.einsum("no,nof->f", g, X[:, :, :nF]) if nF else np.zeros(0)
        ridge = 1e-3 * len(y)
        value = -np.log(p[np.arange(len(y)), y]).sum() + 0.5 * ridge * (theta @ theta)
        return value / len(y), (np.concatenate([grad_b, grad_w]) + ridge * theta) / len(y)

    theta = np.zeros(len(OFFSETS) - 1 + nF)
    if len(y):
        theta = minimize(loss, theta, jac=True, method="L-BFGS-B").x
    b = np.zeros(len(OFFSETS))
    b[free] = theta[: len(OFFSETS) - 1]
    beta = np.zeros(len(FEATURES))
    beta[:nF] = theta[len(OFFSETS) - 1:]
    n = max(int(yr.sum()), 1)
    qt = done & ~tg.yearly
    q_in = qt & (np.abs(off) <= QUARTER_WINDOW)
    counts = np.bincount(off[q_in] + QUARTER_WINDOW, minlength=2 * QUARTER_WINDOW + 1) + 0.5
    nq = max(int(qt.sum()), 1)
    habit = Habit(intercept=b, beta=beta,
                  outside=((int((yr & (off < -WINDOW)).sum()) + 0.5) / (n + 1), (int((yr & (off > WINDOW)).sum()) + 0.5) / (n + 1)),
                  quarter=counts / counts.sum(),
                  quarter_outside=((int((qt & (off < -QUARTER_WINDOW)).sum()) + 0.5) / (nq + 1), (int((qt & (off > QUARTER_WINDOW)).sum()) + 0.5) / (nq + 1)),
                  fitted_to=int(upto))
    if not plain and not first_stage_only:
        habit.late = _fit_late(tg, np.nonzero(yr)[0], habit)
    return habit


STAGES = 4


def _stage(n: int, mode: int) -> np.ndarray:
    """Which stage each of n consecutive rows is in, when the likeliest is row `mode`."""
    k = np.arange(n) - mode
    return np.where(k < 0, 0, np.where(k == 0, 1, np.where(k <= 5, 2, 3)))


def _hazard(p: np.ndarray) -> np.ndarray:
    """The chance of each row given that no earlier row was the day."""
    left = 1.0 - np.concatenate([[0.0], np.cumsum(p)[:-1]])
    return np.clip(p / np.maximum(left, 1e-12), 1e-9, 1.0 - 1e-9)


def _fit_late(tg: Targets, which: np.ndarray, habit: Habit) -> np.ndarray:
    """The second stage. The first stage is fitted to where announcements fall. Read day by day it is too sure
    of itself once its likeliest day has gone by with no announcement, because the companies that reach that
    point are the ones whose habit had changed. This fits, stage by stage, a line in log odds from the first
    stage's chance of tomorrow to the frequency of it, on the same announcements."""
    logit, stage, y = [], [], []
    for i in which:
        first, p = distribution(tg, i, habit)
        k = int(tg.actual[i]) - first
        if not 0 <= k < len(p):
            continue
        hz = _hazard(p)[: k + 1]
        logit.append(np.log(hz / (1.0 - hz)))
        stage.append(_stage(len(p), int(np.argmax(p)))[: k + 1])
        y.append(np.r_[np.zeros(k), 1.0])
    if not logit:
        return np.tile([0.0, 1.0], (STAGES, 1))
    logit, stage, y = np.concatenate(logit), np.concatenate(stage), np.concatenate(y)
    out = np.tile([0.0, 1.0], (STAGES, 1))
    for s in range(STAGES):
        m = stage == s
        if m.sum() < 200 or y[m].sum() < 20:
            continue

        def loss(theta, x=logit[m], t=y[m]):
            z = theta[0] + theta[1] * x
            q = 1.0 / (1.0 + np.exp(-z))
            value = -(t * np.log(np.maximum(q, 1e-12)) + (1.0 - t) * np.log(np.maximum(1.0 - q, 1e-12))).mean()
            return value, np.array([(q - t).mean(), ((q - t) * x).mean()])

        out[s] = minimize(loss, np.array([0.0, 1.0]), jac=True, method="L-BFGS-B").x
    return out


LATE_SPAN, LATE_DECAY = 80, 0.93
SPAN = 2 * QUARTER_WINDOW + 1 + LATE_SPAN + 80


def distribution(tg: Targets, i: int, habit: Habit) -> tuple[int, np.ndarray]:
    """For target i, the first row it gives a chance to and the chance of that row and each one after it. The
    chances sum to one and none falls within EARLIEST days of the previous announcement."""
    half = WINDOW if tg.yearly[i] else QUARTER_WINDOW
    early, late = habit.outside if tg.yearly[i] else habit.quarter_outside
    if tg.yearly[i]:
        inside = _softmax(habit.intercept + tg.X[i].astype(float) @ habit.beta)
    else:
        inside = habit.quarter
    lo = int(tg.anchor[i]) - half
    start = min(int(tg.made[i]) + EARLIEST, lo)
    first = start
    p = np.zeros(lo - start + 2 * half + 1 + LATE_SPAN)
    if lo > start:
        p[: lo - start] = early / (lo - start)
    p[lo - start: lo - start + 2 * half + 1] = (1.0 - early - late) * inside
    tail = LATE_DECAY ** np.arange(LATE_SPAN)
    p[lo - start + 2 * half + 1:] = late * tail / tail.sum()
    p[: max(int(tg.made[i]) + EARLIEST - first, 0)] = 0.0
    p = p / p.sum()
    if habit.late is not None and tg.yearly[i]:
        hz = _hazard(p)
        a = habit.late[_stage(len(p), int(np.argmax(p)))]
        hz = 1.0 / (1.0 + np.exp(-(a[:, 0] + a[:, 1] * np.log(hz / (1.0 - hz)))))
        hz[-1] = 1.0
        p = hz * np.concatenate([[1.0], np.cumprod(1.0 - hz)[:-1]])
    return first, p


def walk_forward(tg: Targets, plain: bool = False, first_year: int = 2018, first_stage_only: bool = False) -> tuple[list[Habit], np.ndarray]:
    """A fit at the start of each year from the announcements made before it, and for each target the number of
    the fit in force when its prediction is formed. Targets formed before the first fit use the first fit: they
    are outside every scored period."""
    days = trading_days()
    last = int(max(tg.actual.max(), tg.made.max()))
    cuts = [int(days.searchsorted(pd.Timestamp(year=y, month=1, day=1))) - 1 for y in range(first_year, max(days[last].year, first_year) + 1)]
    habits = [fit(tg, c, plain, first_stage_only) for c in cuts]
    which = np.clip(np.searchsorted(np.array(cuts), tg.made, side="left") - 1, 0, len(cuts) - 1)
    return habits, which


NO_HISTORY = 1.0 / 400.0
SMALL = 0.005


NOTICE_SHARES = {
    ("release", "before", "before"): (0.002, 0.982, 0.007), ("release", "before", "after"): (0.005, 0.822, 0.119),
    ("release", "after", "before"): (0.013, 0.893, 0.037), ("release", "after", "after"): (0.007, 0.974, 0.006),
    ("release", None, "before"): (0.002, 0.874, 0.073), ("release", None, "after"): (0.095, 0.846, 0.008),
    ("call", "before", "before"): (0.002, 0.956, 0.028), ("call", "before", "after"): (0.005, 0.909, 0.059),
    ("call", "after", "before"): (0.292, 0.542, 0.083), ("call", "after", "after"): (0.008, 0.987, 0.002),
    ("call", None, "before"): (0.002, 0.886, 0.045), ("call", None, "after"): (0.739, 0.217, 0.002),
}


CALENDAR_SHARES = (0.021, 0.898, 0.018)
WIDTH = 240


SILENCE, SILENCE_PRIOR, SILENCE_MOST = 45, 2.0, 0.97
FIRST_NOTICE = pd.Timestamp("2018-03-01")


def usual_source(came: list[tuple[str, int]]) -> str | None:
    """The source most of a company's notices have come from, given each notice's source and the row from
    which it was known: of two with as many, the one that carried the latest, and then the first by name.
    A tie must not be left to the order of a set of names, which differs from one process to the next."""
    count, latest = {}, {}
    for source, known in came:
        count[source], latest[source] = count.get(source, 0) + 1, max(latest.get(source, -1), known)
    return max(sorted(count), key=lambda source: (count[source], latest[source])) if count else None


class Schedule:
    """The chance, at each close, that a security's next release falls on each coming session.

    `releases` is the history of observed releases. `notices` maps a source name to a table of dated notices,
    each usable from its `known` row. `all` holds notices from filings and newswires. `every` holds those and
    the dates a prior results release gave for the next one, and is used in place of `all` when supplied
    (`later`). `pages` holds dates from a company's own website. A row marked `standing`, such as an entry in
    a list of coming events, may have been public before the previous release. `calendar` holds dates from
    a table of several quarters' dates and is read only with `calendars`.

    `silence` lowers the chance of the sessions just ahead while a company that usually gives notice has
    given none. It treats a source as complete unless `coverage` gives the share of its notices on record by
    quarter. It is off by default: it lowered loss in the period its settings were chosen on and not in the
    four years after (docs/risk-model-spec-v3.tex, "How much does uncertainty about the date cost?")."""

    def __init__(self, dates, sec_ids, *, releases, notices=None, coverage=None, use_notices: bool | str = True, plain: bool = False,
                 notice_right: tuple | None = None, upto: int | None = None, silence: bool = False,
                 held: bool = True, later: bool = True,
                 calendars: bool = False, pages: bool = True):
        days = trading_days()
        dates = pd.DatetimeIndex(dates)
        if dates.empty or dates[0].year < 2018 or dates[-1] > days[-1]:
            raise ValueError("use exchange dates from 2018 through 2028")
        self.base = int(days.searchsorted(dates[0]))
        if not (days[self.base:self.base + len(dates)] == dates).all():
            raise ValueError("the panel's dates are not the exchange calendar's")
        self.T, self.S = len(dates), len(sec_ids)
        self._views: tuple = (-1, {})
        rows = releases.sort_values(["unit", "row"])
        notices = {} if notices is None else notices
        if upto is not None:
            rows = rows[rows.row <= upto]
        if (rows.empty or rows.duplicated(["unit", "row"]).any() or
                not rows.unit.isin(range(self.S)).all() or not rows.row.isin(range(len(days))).all()):
            raise ValueError("give distinct historical releases on exchange rows for panel securities")
        tg = targets(rows, by="unit")
        habits, which = walk_forward(tg, plain)
        late_share = rows.groupby("unit").late.apply(lambda s: s.to_numpy())
        rows_of = rows.groupby("unit").row.apply(lambda s: s.to_numpy())

        by_unit: dict[int, list] = {}
        if use_notices:
            source = ("every" if later and "every" in notices else "all") if use_notices is True else use_notices
            for src in [source] + (["calendar"] if calendars else []) + (["pages"] if pages else []):
                for n in notices[src].itertuples() if src in notices else ():
                    if upto is None or n.known <= upto:
                        by_unit.setdefault(n.unit, []).append(n)
        unit, start, stop, first, actual, cum = [], [], [], [], [], []
        self.notice_use = []
        first_row = int(days.searchsorted(FIRST_NOTICE))
        opens, lead = [], []
        seen = []
        capture = None
        if held and silence and by_unit and use_notices != "filed":
            capture = {w: {q.ordinal: float(v) for q, v in c.dropna().items()} for w, c in (coverage or {}).items()}
        for i in range(len(tg.cik)):
            u, made, act = int(tg.cik[i]), int(tg.made[i]), int(tg.actual[i])
            end = act if act >= 0 else 10**9
            f, p = distribution(tg, i, habits[which[i]])
            regimes = [(made, f, p)]

            for n in sorted((n for n in by_unit.get(u, []) if (made <= n.known or n.standing) and n.known < end),
                            key=lambda n: (max(n.known, made), n.known)):
                known = max(int(n.known), made)
                given = n.when if isinstance(n.when, str) else None
                k = int(np.searchsorted(rows_of[u], made, side="right"))
                past = late_share[u][max(k - MEMORY, 0):k]
                usual = "after" if len(past) and past.mean() > 0.5 else "before"
                when = given or usual
                named = int(n.row_open) if when == "before" else int(n.row_close)
                far = named - made > STANDING_FAR if n.standing else named - known > 80
                if named <= known or far or named - made < EARLIEST:
                    continue

                share = np.array(notice_right or (CALENDAR_SHARES if n.table else
                                                  NOTICE_SHARES[("call" if n.kind == "call" else "release", given, usual)]))
                lo, hi = named - f - 1, named - f + 2
                share, lo = share[max(-lo, 0):], max(lo, 0)
                q = np.zeros(max(len(p), hi))
                q[:len(p)] = p
                q[: max(known - f + 1, 0)] = 0.0
                q[lo:hi] = 0.0
                q = (1.0 - share.sum()) * q / q.sum() if q.sum() > 0 else q
                q[lo:hi] += share
                q[: max(known - f + 1, 0)] = 0.0
                regimes.append((known, f, q / q.sum()))
                self.notice_use.append((u, known, named, act))
            opens.append(len(unit))
            lead.append(act - regimes[1][0] if len(regimes) > 1 and act >= 0 else 0)
            seen.append(1.0)
            if capture is not None:
                usual = usual_source([(n.accession.split(":")[0] if ":" in n.accession else "filed", n.known)
                                      for n in by_unit.get(u, []) if n.known < made])
                if usual is not None:
                    due = days[min(made + QUARTER, len(days) - 1)].to_period("Q").ordinal
                    seen[-1] = capture.get(usual, {}).get(due, 1.0)
            for k, (begin, f, q) in enumerate(regimes):
                c = np.ones(WIDTH + 1)
                m = min(len(q), WIDTH)
                c[0] = 0.0
                c[1:m + 1] = np.cumsum(q[:m])
                c[m + 1:] = c[m]
                unit.append(u); start.append(begin); first.append(f); actual.append(act); cum.append(c)
                stop.append(regimes[k + 1][0] if k + 1 < len(regimes) else end)
        self.first, self.actual = np.array(first), np.array(actual)
        self.cum = np.stack(cum).astype(np.float32)
        self.quiet = None
        if silence and self.notice_use:
            self.quiet = self._silence(tg, np.array(opens), np.array(lead), first_row, days, len(unit), np.array(seen))
        self.regime = np.full((self.T, self.S), -1, dtype=np.int32)
        for e, (u, a, b) in enumerate(zip(unit, start, stop)):
            lo, hi = max(a - self.base, 0), min(b - self.base, self.T)
            if hi > lo:
                self.regime[lo:hi, u] = e

    def chance(self, t: int, idx: np.ndarray, h) -> np.ndarray:
        """The chance that each security in idx announces in rows t+1 .. t+h, from the schedule alone. `h` is
        one number of days, or one for each security."""
        e = self.regime[t, idx]
        g = self.base + t
        h = np.broadcast_to(np.asarray(h), (len(idx),))
        out = 1.0 - (1.0 - NO_HISTORY) ** h
        has = e >= 0
        e, hh = e[has], h[has]
        at = lambda row: self.cum[e, np.clip(row - self.first[e] + 1, 0, WIDTH)].astype(float)
        c0, c1 = at(g), at(g + hh)
        left = 1.0 - c0
        got = c1 - c0
        if self.quiet is not None:
            step = np.arange(SILENCE + 1)
            by = self.cum[e[:, None], np.clip(g + step[None, :] - self.first[e][:, None] + 1, 0, WIDTH)].astype(float)
            lost = np.cumsum(np.diff(by, axis=1) * self.quiet[e], axis=1)
            got = got - np.where(hh > 0, lost[np.arange(len(e)), np.clip(hh, 1, SILENCE) - 1], 0.0)
            left = left - lost[:, -1]
        out[has] = np.where(left > 1e-6, np.clip(got / np.maximum(left, 1e-6), 0.0, 1.0), out[has])
        return out

    @staticmethod
    def _silence(tg: Targets, opens: np.ndarray, lead: np.ndarray, first_row: int, days, regimes: int,
                 seen: np.ndarray | None = None) -> np.ndarray:
        """For each regime, the chance that a notice would have come by now if the announcement were 1, 2, ..
        SILENCE rows ahead: zero once a notice is out, and before that the company's share of announcements
        with a notice times the share of its notices that came at least that far ahead. The company's record is
        its announcements before the target was made; the record of all companies is theirs before the
        calendar year in which it was made. `seen` is, for each target, the fraction of the company's notices
        the source would have shown (1 when it is complete): an announcement counts for that much when the
        share with a notice is taken, and the chance that a notice would have been found by now is that much
        of the chance that one was given."""
        seen = np.ones(len(lead)) if seen is None else seen
        made, act, who = np.asarray(tg.made), np.asarray(tg.actual), np.asarray(tg.cik)
        ahead = np.arange(1, SILENCE + 1)
        counted = (act >= first_row)
        pooled = {}
        for year in range(days[first_row].year + 1, days[-1].year + 1):
            m = counted & (act < int(days.searchsorted(pd.Timestamp(year, 1, 1))))
            gave = lead[m][lead[m] > 0]
            if m.sum() >= 200 and len(gave) >= 50:
                pooled[year] = (min(len(gave) / seen[m].sum(), 1.0), (gave[:, None] >= ahead[None, :]).mean(axis=0))
        out = np.zeros((regimes, SILENCE), dtype=np.float32)
        record: dict[int, list] = {}
        for i in np.argsort(made, kind="stable"):
            year = days[min(int(made[i]), len(days) - 1)].year
            if year in pooled:
                share0, surv0 = pooled[year]
                past = [(x, s) for a, x, s in record.get(int(who[i]), []) if a <= made[i]][-MEMORY:]
                own = np.array([x for x, _ in past], dtype=int)
                gave = own[own > 0]
                share = min((len(gave) + SILENCE_PRIOR * share0) / (sum(s for _, s in past) + SILENCE_PRIOR), SILENCE_MOST)
                surv = ((gave[:, None] >= ahead[None, :]).sum(axis=0) + SILENCE_PRIOR * surv0) / (len(gave) + SILENCE_PRIOR)
                out[opens[i]] = share * seen[i] * surv
            if counted[i]:
                record.setdefault(int(who[i]), []).append((int(act[i]), int(lead[i]), float(seen[i])))
        return out

    def set_views(self, t: int, views: dict) -> None:
        self._views = (t, views)

    def expected(self, t: int, idx: np.ndarray, h) -> np.ndarray:
        """The expected number of announcements by each security in idx over rows t+1 .. t+h, given what was
        public at the close of row t: the schedule's chance, and where that day's option readings spoke, theirs.
        Inside each stretch between two expiries the days keep the shares the schedule gave them."""
        out = self.chance(t, idx, h)
        when, views = self._views
        if when == t and views:
            h = np.broadcast_to(np.asarray(h), (len(idx),))
            for i in np.nonzero(np.isin(idx, list(views)))[0]:
                days, by = views[int(idx[i])]
                d = np.concatenate([[0], days, [int(h[i])]])
                c = self.chance(t, np.full(len(d), idx[i]), d)
                c[0] = 0.0
                days, by, c_at, c_h = d[:-1], np.concatenate([[0.0], by]), c[:-1], c[-1]
                k = int(np.searchsorted(days, h[i], side="left")) - 1
                if k + 1 < len(days):
                    span, step = c_at[k + 1] - c_at[k], by[k + 1] - by[k]
                    share = (c_h - c_at[k]) / span if span > 1e-9 else (h[i] - days[k]) / (days[k + 1] - days[k])
                    out[i] = by[k] + step * share
                else:
                    left = 1.0 - c_at[k]
                    share = (c_h - c_at[k]) / left if left > 1e-9 else 1.0 - (1.0 - NO_HISTORY) ** (h[i] - days[k])
                    out[i] = by[k] + (1.0 - by[k]) * share
        out[out < SMALL] = 0.0
        return out
