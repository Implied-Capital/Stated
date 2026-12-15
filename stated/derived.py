"""Read-only, period-aligned expressions over saved features and dated tables."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from itertools import groupby
import json
from math import isfinite
from numbers import Real
import operator
from pathlib import Path
import re

from .features import _available, _day, _source_time
from .store import RecordStore


def _period(label):
    match = re.fullmatch(r"(FY|CY|fiscal(?: year)?)\s*(\d{4})(Q[1-4])?", str(label).strip(), re.I)
    if match:
        kind, year, quarter = match.groups()
        return ("CY" if kind.upper() == "CY" else "FY") + year + (quarter or "").upper()


def _previous(period, steps):
    if not period:
        return None
    year = int(period[2:6])
    if steps == "year":
        return f"{period[:2]}{year - 1:04}{period[6:]}"
    if len(period) == 6:
        return f"{period[:2]}{year - steps:04}"
    year, quarter = divmod(year * 4 + int(period[-1]) - 1 - steps, 4)
    return f"{period[:2]}{year:04}Q{quarter + 1}"


def _binary(operation, reverse=False):
    def combine(self, other):
        if not isinstance(other, Operand) and not (isinstance(other, Real) and isfinite(other)):
            raise TypeError("Combine features with other features or finite numbers")
        if self._axis and getattr(other, "_axis", None):
            raise ValueError("Sum one set of shares before combining it with another")
        left, right = (other, self) if reverse else (self, other)
        return _Expression(operation, left, right)
    return combine


class Operand:
    """Arithmetic on a feature builds a formula. Only compute() reads the saved values."""

    _axis = None
    __add__ = __radd__ = _binary(operator.add)
    __sub__ = _binary(operator.sub)
    __rsub__ = _binary(operator.sub, True)
    __mul__ = __rmul__ = _binary(operator.mul)
    __truediv__ = _binary(operator.truediv)
    __rtruediv__ = _binary(operator.truediv, True)

    def __pow__(self, exponent):
        if type(exponent) is not int or exponent < 1:
            raise ValueError("Use a positive integer exponent")
        return _Expression(operator.pow, self, exponent)

    def sum(self, axis=None):
        """Reduce the members of one complete allocation to a scalar feature."""
        if not self._axis or axis not in (None, self._axis):
            raise ValueError("Sum over the axis of a Feature.shares input")
        return _Expression(sum, self, None)

    def lag(self, periods=1):
        """Read an earlier fiscal or calendar period as known at the current cutoff."""
        if type(periods) is not int or periods < 1:
            raise ValueError("lag needs a positive integer number of periods")
        return _Expression(_previous, self, periods)

    def yoy(self):
        """Fractional change from the same period one year ago."""
        return self / _Expression(_previous, self, "year") - 1

    def _sources(self):
        yield self

    def _evaluate(self, period, history, inputs):
        key = (self, period)
        if key in history:
            inputs[key] = history[key]
            if self._axis:
                return _weights(inputs[key])
            return inputs[key]["value"]

    def compute(self, name, *, as_of=None):
        """Evaluate at each input change, with one row per CIK and UTC day."""
        from .api import _pandas, _today

        pd = _pandas()
        if self._axis:
            raise ValueError("Use .sum() over the shares before computing a scalar feature")
        if not re.fullmatch("[a-z][a-z0-9_]*", name) or name in {"cik", "company", "date", "period", "inputs"}:
            raise ValueError("Choose a non-reserved lowercase output name")
        end = _today() if as_of is None else _day(as_of, "as_of")
        if end > _today():
            raise ValueError("as_of must not be in the future")
        sources = list(dict.fromkeys(self._sources()))
        events = defaultdict(list)
        for source in sources:
            for cik, row in source._rows(end):
                events[cik].append((source, row))
        stamp = f"{name}_available"
        rows = []
        for cik, changes in sorted(events.items()):
            for day, company, period, value, available, inputs in _timeline(self, sources, changes):
                rows.append((cik, company, day, period, value, available, inputs))
        frame = pd.DataFrame(rows, columns=["cik", "company", "date", "period", name, stamp, "inputs"])
        frame["date"] = pd.to_datetime(frame["date"])
        frame[stamp] = pd.to_datetime(frame[stamp], utc=True)
        frame[name] = frame[name].astype("Float64")
        return frame


@dataclass(frozen=True)
class _Expression(Operand):
    operation: Callable
    left: object
    right: object

    @property
    def _axis(self):
        if self.operation is sum:
            return None
        return getattr(self.left, "_axis", None) or getattr(self.right, "_axis", None)

    def _sources(self):
        for child in (self.left, self.right):
            if isinstance(child, Operand):
                yield from child._sources()

    def _evaluate(self, period, history, inputs):
        if self.operation is _previous:
            if previous := _previous(period, self.right):
                return self.left._evaluate(previous, history, inputs)
            return None
        a, b = (child._evaluate(period, history, inputs) if isinstance(child, Operand) else child
                for child in (self.left, self.right))
        if self.operation is sum:
            return sum(a) if a is not None and None not in a else None
        if isinstance(a, tuple):
            return tuple(_scalar(self.operation, item, b) for item in a)
        if isinstance(b, tuple):
            return tuple(_scalar(self.operation, a, item) for item in b)
        return _scalar(self.operation, a, b)


def _scalar(operation, a, b):
    if a is None or b is None:
        return None
    try:
        result = operation(float(a), float(b))
    except (ZeroDivisionError, OverflowError):
        return None
    return result if isfinite(result) else None


def _timeline(formula, sources, changes):
    # Install all releases on a day before evaluating. A later correction can change
    # today's denominator, never an earlier output or the identity of the current period.
    history, latest, company = {}, {}, None

    def by_day(event):
        return event[1]["date"]

    for day, batch in groupby(sorted(changes, key=by_day), by_day):
        for source, row in batch:
            company = row.get("company", company)
            period = _period(row["period"])
            history[source, period] = row
            last = latest.get(source)
            if last and period and last[:2] == period[:2] and len(last) == len(period):
                period = max(last, period)
            latest[source] = period
        periods = latest.values()
        comparable = all(periods) and len({(p[:2], len(p)) for p in periods}) == 1
        current = max(periods) if comparable else None
        inputs, value = {}, None
        if len(sources) == 1 or current:
            value = formula._evaluate(current, history, inputs)
        stamps = [row["available"] for row in inputs.values()]
        available = max(stamps) if value is not None and stamps and all(stamps) else None
        yield day, company, current, value, available, tuple(inputs.values())


@dataclass(eq=False)
class _Input(Operand):
    _rows: Callable
    _axis: str | None = None


def saved(name, *, db=None):
    """Use an existing feature by key without repeating its definition."""
    return _Input(lambda end: saved_rows(name, db, end))


def shares(name, *, db=None, axis="member"):
    """Use the standing members of a closed-list share feature at each reading."""
    if not isinstance(axis, str) or not axis.strip():
        raise ValueError("Choose a name for the share axis")
    return _Input(lambda end: saved_rows(name, db, end, members=True), axis)


def _weights(row):
    from .relationships import TOLERANCE

    weights = [member.get("value") for member in row["members"]]
    if row["value"] != 1 or any(w is None or not 0 <= w <= 1 for w in weights):
        return None
    total = sum(weights)
    if abs(total - 1) <= TOLERANCE:
        return tuple(w / total for w in weights)


def _allocations(store, definition_id):
    """Batch the same standing-member lookup as relationships._members for a full export."""
    changes = defaultdict(list)
    for entity, linked, day, identity, encoded in store._db.execute(
            f"""SELECT s.id, a.as_of, v.as_of, v.id, v.attributes
                FROM records v JOIN links a ON a.from_key = v.record_key AND a.relation = 'about'
                JOIN records s ON s.record_key = a.to_key AND s.kind = 'Entity'
                WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') IS NULL
                  AND json_extract(v.attributes, '$.set') = ? AND {store._seen('v')}
                  AND {store._seen('a', link=True)} ORDER BY v.as_of, v.record_key""", (definition_id,)):
        changes[entity].append((max(linked, day), json.loads(encoded) | {"id": identity, "as_of": day}))

    def standing(entity, day):
        current = {m["key"]: m for start, m in changes[entity] if start <= day}
        return [m for m in current.values() if not m.get("retired")]

    return standing


def saved_rows(name, db, end, expected=None, *, members=False):
    from .api import _cik, _workspace

    with RecordStore(_workspace(db, create=False), as_of=end, read_only=True) as store:
        definition = store.read_feature(name)
        if expected and not expected._matches(definition):
            raise ValueError(f"The saved definition of {name} differs from this feature")
        if definition.type not in ("number", "count", "boolean"):
            raise ValueError(f"Expected a numeric feature, got {name}")
        if members and not (definition.type == "number" and definition.categories):
            raise ValueError(f"Expected a closed list of shares in {name}")
        allocations = _allocations(store, definition.id) if members else None
        issuers, seen, after = {}, set(), None
        while True:
            page = store.feature_values(name, after=after)
            for row in page.values:
                entity = row["entity_id"]
                if entity not in issuers:
                    cik = _cik(store.read(entity).attributes.get("cik"))
                    if cik in seen:
                        raise ValueError(f"Multiple companies with CIK {cik} in {name}")
                    seen.add(cik)
                    issuers[entity] = cik
                if isinstance(row["value"], list):
                    raise ValueError(f"Expected a single value per reading in {name}")
                standing = allocations(entity, row["date"]) if members else None
                stamp = _available(store, store._record_key(row["id"]), row["date"], standing=standing)
                reading = dict(key=name, company=row["entity"], date=row["date"], id=row["id"],
                               period=row["period"], value=row["value"], evidence=row["evidence"],
                               available=_source_time({"published": stamp}))
                if members:
                    reading["members"] = standing
                yield issuers[entity], reading
            if not page.has_more:
                return
            after = page.values[-1]["id"]


def from_table(name, table):
    """Use a numeric column of a local CSV or DataFrame with cik, period and available."""
    from .api import _pandas
    from .returns import _check_frame, _identities, _numbers

    pd = _pandas()
    path = Path(table).expanduser() if isinstance(table, (str, Path)) else None
    if path:
        table = pd.read_csv(path, dtype={"cik": str})
    if name in {"period", "available", "cik"}:
        raise ValueError("Choose a separate column for the feature value")
    _check_frame(table, name, {"cik", "available", "period", name})
    rows, seen = [], set()
    for index, (cik, period, stamp, value) in enumerate(zip(
            _identities(table.cik), table.period, table.available, _numbers(table[name], name)), 1):
        available = _source_time({"published": str(stamp)})
        if not available or not _period(period):
            raise ValueError(f"Row {index}: use a timestamp with timezone for available and a period like FY2025Q1")
        key = cik, _period(period), available
        if key in seen:
            raise ValueError(f"Duplicate release of {name} at row {index}")
        seen.add(key)
        rows.append((cik, dict(key=name, table=str(path) if path else None, row=index, period=period,
                               date=available.date().isoformat(), available=available,
                               value=None if pd.isna(value) else value)))
    rows.sort(key=lambda item: item[1]["available"])
    return _Input(lambda end: ((cik, row.copy()) for cik, row in rows if row["date"] <= end))
