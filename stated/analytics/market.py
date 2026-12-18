"""Read dated issuer mappings and security returns on a supplied trading calendar."""

from dataclasses import dataclass
import math

from ..utils.dates import _day
from ..features.imported import _availability, _rows, _stamp


@dataclass(frozen=True)
class Membership:
    date: str
    security_id: str
    issuer_id: str
    membership_row: int
    membership_known: str


@dataclass(frozen=True)
class Observation(Membership):
    return_row: int | None
    return_value: float | None
    return_known: str | None


@dataclass(frozen=True)
class Decision(Membership):
    close: str
    tradability_row: int | None
    tradability_known: str | None
    excluded: str | None


def _table(store, source_id, required):
    source = store.read(source_id)
    if source.kind != "Source" or source.attributes.get("format") != "csv":
        raise ValueError(f"{source_id} must be a table Source")
    columns = source.attributes["columns"]
    missing = sorted(set(required) - set(columns))
    if missing:
        raise ValueError(f"{source_id} is missing columns {missing}")
    release = [_stamp(source.attributes["published"])]
    if "retrieved_at" in source.attributes:
        release.append(_stamp(source.attributes["retrieved_at"]))
    for number, fields, start, end in _rows(store.read_source_text(source.id)):
        row = dict(zip(columns, fields, strict=True))
        try:
            stamps = release + ([_stamp(row["available"])] if "available" in row else [])
            day, instant = _availability(stamps)
            if store.as_of and day > store.as_of:
                continue
            for key in ("security_id", "issuer_id"):
                if key in row and (not row[key] or row[key] != row[key].strip()):
                    raise ValueError(f"missing or untrimmed {key}")
        except ValueError as error:
            raise ValueError(f"{source_id} row {number}: {error}") from None
        yield number, row, instant or day


def _intervals(store, membership):
    groups = {}
    for number, row, known in _table(store, membership, ("issuer_id", "security_id", "start", "end", "available")):
        start = _day(row["start"], f"membership row {number} start")
        end = _day(row["end"], f"membership row {number} end") if row["end"] else None
        if end and end <= start:
            raise ValueError(f"membership row {number} must end after it starts")
        groups.setdefault(row["security_id"], []).append((start, number, end, row["issuer_id"], known))
    for security, intervals in groups.items():
        intervals.sort()
        for previous, current in zip(intervals, intervals[1:]):
            if not previous[2] or previous[2] > current[0]:
                raise ValueError(f"overlapping membership for {security} on rows {previous[1]} and {current[1]}")
    return groups


def _calendar(store, calendar):
    days = set()
    for number, row, known in _table(store, calendar, ("date",)):
        day = _day(row["date"], f"calendar row {number}")
        if store.as_of and day > store.as_of:
            continue
        if day in days:
            raise ValueError(f"duplicate calendar date on row {number}")
        if known[:10] > day:
            raise ValueError(f"calendar row {number} was released after its session")
        days.add(day)
    return days


def _members(store, days, membership):
    sessions = sorted(days)
    result = []
    for security, intervals in _intervals(store, membership).items():
        for start, number, end, issuer, known in intervals:
            for day in sessions:
                if day >= start and day >= known[:10] and (not end or day < end):
                    result.append(Membership(day, security, issuer, number, known))
    return sorted(result, key=lambda item: (item.date, item.security_id))


def memberships(store, *, calendar, membership):
    """List the active security to issuer mappings known by the end of each supplied day."""
    return _members(store, _calendar(store, calendar), membership)


def _before(known, close):
    """A date alone proves availability only on subsequent days."""
    day, instant = _stamp(known)
    return day < close.date().isoformat() if instant is None else instant < close


def closes(store, calendar):
    """Session date to UTC closing instant. Require explicit times, including on early closes."""
    sessions = {}
    for number, row, known in _table(store, calendar, ("date", "close")):
        day = _day(row["date"], f"calendar row {number}")
        if store.as_of and day > store.as_of:
            continue
        try:
            date, close = _stamp(row["close"])
        except ValueError as error:
            raise ValueError(f"calendar row {number}: {error}") from None
        if date != day or close is None:
            raise ValueError(f"calendar row {number} needs a closing timestamp on its UTC date")
        if day in sessions:
            raise ValueError(f"duplicate calendar date on row {number}")
        if not _before(known, close):
            raise ValueError(f"calendar row {number} was not known before the close")
        sessions[day] = close
    return dict(sorted(sessions.items()))


def decisions(store, *, calendar, membership, tradability):
    """Use listings known before the close. Test tradability afresh at each close, independently of returns."""
    sessions = closes(store, calendar)
    flags = {}
    for number, row, known in _table(store, tradability, ("date", "security_id", "tradable", "available")):
        day = _day(row["date"], f"tradability row {number}")
        if store.as_of and day > store.as_of:
            continue
        if day not in sessions:
            raise ValueError(f"tradability row {number} is outside the trading calendar")
        key = day, row["security_id"]
        if key in flags:
            raise ValueError(f"duplicate security and date on tradability row {number}")
        if row["tradable"] not in ("true", "false", ""):
            raise ValueError(f"expected true, false or blank on tradability row {number}")
        flags[key] = number, known, row["tradable"]
    result = []
    for member in _members(store, sessions, membership):
        close = sessions[member.date]
        if not _before(member.membership_known, close):
            continue
        number, known, flag = flags.get((member.date, member.security_id), (None, None, ""))
        if known is None or not _before(known, close):
            number, known, flag = None, None, ""
        excluded = {"true": None, "false": "not_tradable", "": "unknown_tradability"}[flag]
        result.append(Decision(member.date, member.security_id, member.issuer_id, member.membership_row,
                               member.membership_known, close.isoformat().replace("+00:00", "Z"),
                               number, known, excluded))
    return result


def _returns(store, days, returns, convention):
    if not isinstance(convention, str) or not convention.strip():
        raise ValueError("give a return convention")
    readings = {}
    for number, row, known in _table(store, returns, ("date", "security_id", "return", "convention", "available")):
        day = _day(row["date"], f"returns row {number}")
        if store.as_of and day > store.as_of:
            continue
        key = day, row["security_id"]
        if day not in days:
            raise ValueError(f"returns row {number} is outside the trading calendar")
        if row["convention"] != convention:
            raise ValueError(f"returns row {number} must use {convention!r}")
        if key in readings:
            raise ValueError(f"duplicate security and date on returns row {number}")
        if known[:10] < day:
            raise ValueError(f"returns row {number} predates its session")
        value = None
        if row["return"]:
            try:
                value = float(row["return"])
                if not math.isfinite(value):
                    raise ValueError
            except ValueError:
                raise ValueError(f"invalid return on row {number}") from None
        readings[key] = (number, value, known)
    return readings


def observations(store, *, calendar, membership, returns, convention):
    """One row per active security and session. Retain missing observations and both availability bounds."""
    days = _calendar(store, calendar)
    members = _members(store, days, membership)
    readings = _returns(store, days, returns, convention)
    result = []
    for member in members:
        observation = readings.pop((member.date, member.security_id), (None, None, None))
        result.append(Observation(member.date, member.security_id, member.issuer_id, member.membership_row,
                                  member.membership_known, *observation))
    if readings:
        key = min(readings)
        raise ValueError(f"returns row {readings[key][0]} has no known membership for {key}")
    return result
