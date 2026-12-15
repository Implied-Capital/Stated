"""Typed rows on a single filing reading, with field-level references to its citations."""

from bisect import bisect_right
from datetime import date
from itertools import groupby
import json
import re

from .features import _is_day, _source_time, _values
from .store import RecordStore, _names

_TYPES = {str: "string", float: "number", int: "integer", bool: "boolean", date: "date"}
_DTYPES = {"string": "string", "number": "Float64", "integer": "Int64", "boolean": "boolean", "date": "string"}
_RESERVED = {"company", "cik", "date", "as_of", "available", "period", "reading", "evidence", "source", "url"}
_MARK = "\n\nTable schema: "


def schema(definition):
    # The schema is part of the immutable instructions. The scalar value is
    # the number of extracted rows, so existing schedules and checks still apply.
    if definition.type == "count" and definition.units == "rows" and _MARK in definition.instructions:
        raw = definition.instructions.rsplit(_MARK, 1)[1].partition("\n")[0]
        try:
            spec = json.loads(raw)
        except ValueError:
            raise ValueError("Invalid table schema in feature instructions") from None
        if not isinstance(spec, dict) or not isinstance(spec.get("columns"), dict) or not spec.get("key"):
            raise ValueError("Missing table columns or key")
        return spec


def _valid(kind, value):
    if kind == "string":
        return isinstance(value, str) and value.strip()
    if kind == "integer":
        return type(value) is int and -(2**63) <= value < 2**63
    if kind == "number":
        return type(value) in (int, float) and -1e308 <= value <= 1e308
    if kind == "boolean":
        return type(value) is bool
    return kind == "date" and _is_day(value)


def _check(spec, rows, period):
    if not isinstance(rows, list) or (rows and not re.fullmatch(r"(FY|CY)[0-9]{4}(Q[1-4])?", str(period))):
        raise ValueError("give a rows array and label its period like FY2024 or FY2024Q1")
    used, seen = set(), set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != spec["columns"].keys():
            raise ValueError("include exactly the requested columns in each row")
        for column, kind in spec["columns"].items():
            cell = row[column]
            if cell is None and column not in spec["key"]:
                continue
            if (not isinstance(cell, list) or len(cell) != 2 or not _valid(kind, cell[0])
                    or not isinstance(cell[1], list) or not cell[1]
                    or any(type(i) is not int or i < 1 for i in cell[1])):
                raise ValueError(f"{column} needs a {kind} and supporting passage numbers")
            used.update(cell[1])
        key = tuple(row[k][0].strip().casefold() if isinstance(row[k][0], str) else row[k][0] for k in spec["key"])
        if key in seen:
            raise ValueError(f"duplicate table key {key}")
        seen.add(key)
    return sorted(used)


def parse(spec, raw):
    rows, period = raw.get("rows"), raw.get("period")
    passages = _check(spec, rows, period)
    # Store indexes into the citations on this reading, not prompt-local passage numbers.
    positions = {n: i for i, n in enumerate(passages, 1)}
    for row in rows:
        for cell in row.values():
            if cell:
                cell[1] = sorted({positions[n] for n in cell[1]})
    return dict(value=len(rows) or None, period=period if rows else None, table=rows,
                passages=passages, text=f"Extracted {len(rows)} rows." if rows else "No supported rows in the excerpt.")


def check_value(spec, attributes):
    rows = attributes.get("table", [])
    used = _check(spec, rows, attributes.get("period"))
    citations = attributes.get("citations", [])
    if (attributes.get("value") != (len(rows) or None) or used != list(range(1, len(citations) + 1))
            or len({c["source_id"] for c in citations}) > 1):
        raise ValueError("table rows must match the count and citations of one filing")


def _preview(store, definition, excerpts, answer):
    from .single_reading import evidence

    return dict(answer, citations=[store._resolve_citation(c) for c in evidence(store, excerpts, answer)])


def _expand(store, data, as_of, reading=None):
    citations = data.get("citations", [])
    source = store.read(citations[0]["source_id"]) if citations else None
    info = source.attributes if source else {}
    available = _source_time(info)
    if source and (not available or available.date().isoformat() > as_of):
        raise ValueError("table evidence needs a publication timestamp by the cutoff")
    meta = dict(as_of=as_of, reading=reading, period=data.get("period"), available=available,
                source=source.id if source else None, url=info.get("url"))
    results = []
    for row in data.get("table") or [{}]:
        evidence = {k: [citations[i - 1] for i in cell[1]] for k, cell in row.items() if cell}
        results.append(dict(meta, evidence=evidence) | {k: cell[0] if cell else None for k, cell in row.items()})
    return results


class TableFeature:
    """Read one keyed table per filing. A missing table yields one row with a missing key."""

    def __init__(self, name, question, columns, *, key, forms=("10-K",), db=None):
        from .api import Feature

        if not isinstance(question, str) or not question.strip() or _MARK in question:
            raise ValueError("Supply a question for the table")
        if not isinstance(columns, dict) or not columns:
            raise ValueError("Supply columns mapping names to types")
        if any(not isinstance(k, str) or not re.fullmatch("[a-z][a-z0-9_]*", k) or k in _RESERVED
               or not isinstance(v, type) or v not in _TYPES for k, v in columns.items()):
            raise ValueError("Use non-reserved column names and str, float, int, bool or date types")
        if not isinstance(key, (str, list, tuple)):
            raise ValueError("Choose a column or sequence of columns as the key")
        keys = _names(key, "key")
        if not keys or len(set(keys)) != len(keys) or not set(keys) <= columns.keys():
            raise ValueError("Choose one or more distinct columns as the table key")
        self.name = name
        self.key = keys
        self._columns = {k: _TYPES[v] for k, v in columns.items()}
        instructions = question.strip() + _MARK + json.dumps(dict(columns=self._columns, key=keys))
        self._count = Feature(name, instructions, int, units="rows", forms=forms, db=db)

    def _frame(self, rows, usage):
        from .api import _pandas

        pd = _pandas()
        df = pd.DataFrame(rows)
        for col, kind in self._columns.items():
            df[col] = pd.array([row.get(col) for row in rows], dtype=_DTYPES[kind])
        for stamp in ("date", "as_of", "available"):
            df[stamp] = pd.to_datetime(df[stamp], utc=stamp == "available")
        df.attrs.update(usage=usage, feature=self._count.name)
        return df

    def preview(self, tickers=None, *, ciks=None, as_of=None):
        def project(store, definition, excerpts, answer):
            return _expand(store, _preview(store, definition, excerpts, answer), store.as_of)

        rows, usage = self._count._preview(tickers, ciks, as_of, project)
        return self._frame(rows, usage)

    def estimate(self, *args, **kwargs):
        return self._count.estimate(*args, **kwargs)

    def run(self, tickers=None, *, ciks=None, universe=None, start, end=None, frequency="quarterly",
            workers=4, progress=True):
        path, definition, companies, dates, days, usage = self._count._execute(
            tickers, ciks, universe, start, end, frequency, workers, progress)
        rows = []
        with RecordStore(path, as_of=days[-1], read_only=True) as store:
            values = _values(store, definition.id)
            for entity, group in groupby(values, key=lambda v: v[0]):
                if entity not in dates:
                    continue
                history = list(group)
                expanded = {}
                for day in sorted(dates[entity]):
                    i = bisect_right(history, day, key=lambda v: v[3]) - 1
                    if i < 0:
                        raise ValueError(f"Missing table reading for {entity} on {day}")
                    if i not in expanded:
                        _, _, identity, changed, raw = history[i]
                        expanded[i] = _expand(store, json.loads(raw), changed, identity)
                    rows.extend(dict(companies[entity], date=day, **r) for r in expanded[i])
        return self._frame(rows, usage)
