"""Typed rows on a single filing reading, with field-level references to its citations."""

from bisect import bisect_right
from itertools import groupby
from math import isfinite
from numbers import Real
import json
import re

from .feature import Feature
from ..utils.dates import _is_day, _source_time
from ..features import _values
from ..features.derived import _Input, _period
from ..features.reading import evidence
from ..features.tables import _MARK, _RESERVED, _column, _dtype, check_value, parse, schema
from ..utils.frames import _check_frame, _cik, _dates, _identities, _pandas
from ..storage.store import RecordStore, _names
from ..storage.workspace import _workspace


def _preview(store, definition, excerpts, answer):
    return dict(answer, citations=[store._resolve_citation(c) for c in evidence(store, excerpts, answer)])


def _expand(store, data, as_of, reading=None):
    citations = data.get("citations", [])
    source = store.read(citations[0]["source_id"]) if citations else None
    info = source.attributes if source else {}
    available = _source_time(info)
    # A dated local document can establish a daily reading without supplying an intraday timestamp.
    day = info.get("published")
    dated = info.get("document_type") and _is_day(day) and day <= as_of and "retrieved_at" not in info
    if source and not dated and (not available or available.date().isoformat() > as_of):
        raise ValueError("table evidence needs a publication timestamp by the cutoff")
    meta = dict(as_of=as_of, reading=reading, period=data.get("period"), available=available,
                source=source.id if source else None, url=info.get("url"))
    results = []
    for row in data.get("table") or [{}]:
        evidence = {k: [citations[i - 1] for i in cell[1]] for k, cell in row.items() if cell}
        results.append(dict(meta, evidence=evidence) | {k: cell[0] if cell else None for k, cell in row.items()})
    return results


class TableFeature:
    """Read one keyed table per document. A missing table yields one row with a missing key."""

    def __init__(self, name, question, columns, *, key, forms=None, db=None, documents=None):
        if not isinstance(question, str) or not question.strip() or _MARK in question:
            raise ValueError("Supply a question for the table")
        if not isinstance(columns, dict) or not columns:
            raise ValueError("Supply columns mapping names to types")
        if any(not isinstance(k, str) or not re.fullmatch("[a-z][a-z0-9_]*", k) or k in _RESERVED
               for k in columns):
            raise ValueError("Use non-reserved lowercase column names")
        if not isinstance(key, (str, list, tuple)):
            raise ValueError("Choose a column or sequence of columns as the key")
        keys = _names(key, "key")
        if not keys or len(set(keys)) != len(keys) or not set(keys) <= columns.keys():
            raise ValueError("Choose one or more distinct columns as the table key")
        self.name = name
        self.key = keys
        self._columns = {k: _column(v) for k, v in columns.items()}
        instructions = question.strip() + _MARK + json.dumps(dict(columns=self._columns, key=keys))
        if forms is None and documents is None:
            forms = ("10-K",)
        self._count = Feature(name, instructions, int, units="rows", forms=forms, db=db, documents=documents)

    def _frame(self, rows, usage):
        pd = _pandas()
        df = pd.DataFrame(rows)
        for col, kind in self._columns.items():
            df[col] = pd.array([row.get(col) for row in rows], dtype=_dtype(kind))
        for stamp in ("date", "as_of", "available"):
            df[stamp] = pd.to_datetime(df[stamp], utc=stamp == "available")
        df.attrs.update(usage=usage, feature=self._count.name)
        return df

    def preview(self, tickers=None, *, ciks=None, subjects=None, as_of=None):
        def project(store, definition, excerpts, answer):
            return _expand(store, _preview(store, definition, excerpts, answer), store.as_of)

        rows, usage = self._count._preview(tickers, ciks, as_of, project, subjects)
        return self._frame(rows, usage)

    def estimate(self, *args, **kwargs):
        return self._count.estimate(*args, **kwargs)

    def run(self, tickers=None, *, ciks=None, subjects=None, universe=None, start, end=None, frequency="quarterly",
            workers=4, progress=True):
        plan, usage = self._count._execute(
            tickers, ciks, universe, start, end, frequency, workers, progress, subjects)
        rows = []
        with RecordStore(plan.path, as_of=plan.days[-1], read_only=True) as store:
            values = _values(store, plan.definition.id)
            for entity, group in groupby(values, key=lambda v: v[0]):
                if entity not in plan.dates:
                    continue
                history = list(group)
                expanded = {}
                for day in sorted(plan.dates[entity]):
                    i = bisect_right(history, day, key=lambda v: v[3]) - 1
                    if i < 0:
                        raise ValueError(f"Missing table reading for {entity} on {day}")
                    if i not in expanded:
                        _, _, identity, changed, raw = history[i]
                        expanded[i] = _expand(store, json.loads(raw), changed, identity)
                    rows.extend(dict(plan.companies[entity], date=day, **r) for r in expanded[i])
        return self._frame(rows, usage)

    def sum(self, column, *, where=None):
        """Sum a numeric column, optionally matching exact values in other columns."""
        if self._columns.get(column) not in ("number", "integer"):
            raise ValueError("Choose a numeric column to sum")
        if where is not None and (not isinstance(where, dict) or not where.keys() <= self._columns.keys()):
            raise ValueError("Supply a mapping of table columns to filter values")
        filters = dict(where or {})

        def total(rows):
            for key, expected in filters.items():
                rows = rows.loc[rows[key].eq(expected)]
            if len(rows) and rows[column].notna().all():
                return sum(rows[column].tolist())

        return self.reduce(total)

    def reduce(self, function):
        """Apply a scalar function to each saved table in isolation, with no new readings."""
        if not callable(function):
            raise ValueError("Supply a function of one DataFrame")
        return _Input(lambda end: self._reductions(function, end))

    def _reductions(self, function, end):
        pd = _pandas()
        issuers, seen = {}, set()
        with RecordStore(_workspace(self._count.db, create=False), as_of=end, read_only=True) as store:
            definition = store.read_feature(self.name)
            if not self._count._matches(definition):
                raise ValueError(f"The saved definition of {self.name} differs from this feature")
            for entity, company, identity, day, encoded in _values(store, definition.id):
                if entity not in issuers:
                    cik = _cik(store.read(entity).attributes.get("cik"))
                    if cik in seen:
                        raise ValueError(f"Multiple companies with CIK {cik} in {self.name}")
                    seen.add(cik)
                    issuers[entity] = cik
                data = json.loads(encoded)
                available = value = None
                if data.get("table"):
                    rows = _expand(store, data, day)
                    available = rows[0]["available"]
                    frame = pd.DataFrame({k: pd.array([row[k] for row in rows], dtype=_dtype(t))
                                          for k, t in self._columns.items()})
                    value = function(frame)
                    if not pd.api.types.is_scalar(value):
                        raise ValueError("A table reduction must return one number or a missing value")
                    if pd.isna(value):
                        value = None
                    elif not isinstance(value, Real) or not isfinite(value):
                        raise ValueError("A table reduction must return a finite number or a missing value")
                    else:
                        value = float(value)
                yield issuers[entity], dict(key=self.name, id=identity, company=company, period=data.get("period"),
                                            date=day, available=available, value=value, evidence=data.get("citations", []))


def join_tables(left, right, *, on, validate="one_to_one"):
    """Inner join by company, cutoff, reporting period and nonmissing row keys."""
    from ..features.derived import _period
    pd = _pandas()
    if not isinstance(on, (str, list, tuple)):
        raise ValueError("Choose a column or sequence of columns for on")
    names = _names(on, "on")
    if not names or len(set(names)) != len(names) or _RESERVED.intersection(names):
        raise ValueError("Choose distinct table columns for on")
    if validate not in ("one_to_one", "one_to_many", "many_to_one"):
        raise ValueError("Choose a join with at least one unique side")
    keys = ["cik", "date", "period", *names]

    def prepare(table):
        _check_frame(table, "table", {*keys, "available"})
        frame = table.dropna(subset=keys).copy()
        frame["cik"] = _identities(frame.cik)
        frame["date"] = _dates(frame.date, "date")
        frame["period"] = frame.period.map(_period)
        if frame.period.isna().any():
            raise ValueError("Use periods like FY2025 or FY2025Q1")
        stamps = frame.available.map(lambda t: _source_time({"published": str(t)}))
        frame["available"] = pd.to_datetime(stamps, utc=True)
        if frame.available.isna().any() or (frame.available.dt.tz_localize(None).dt.normalize() > frame.date).any():
            raise ValueError("Supply time-zoned publication timestamps by each cutoff")
        return frame

    result = prepare(left).merge(prepare(right), on=keys, suffixes=("_left", "_right"), validate=validate)
    result["available"] = result[["available_left", "available_right"]].max(axis=1)
    return result
