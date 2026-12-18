"""Table column types, response parsing and citation checks for document readings."""

from datetime import date
import json
import re

from ..utils.dates import _is_day

_TYPES = {str: "string", float: "number", int: "integer", bool: "boolean", date: "date"}
_DTYPES = {"string": "string", "number": "Float64", "integer": "Int64", "boolean": "boolean", "date": "string"}
_RESERVED = {"subject", "company", "cik", "date", "as_of", "available", "period", "reading", "evidence", "source", "url"}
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


def _column(value):
    if isinstance(value, type) and value in _TYPES:
        return _TYPES[value]
    if (isinstance(value, (list, tuple)) and value
            and all(isinstance(label, str) and label.strip() == label and label for label in value)
            and len(set(value)) == len(value)):
        return list(value)
    raise ValueError("Choose a scalar type or a list of distinct nonblank strings for each column")


def _dtype(kind):
    return "category" if isinstance(kind, list) else _DTYPES[kind]


def _valid(kind, value):
    if isinstance(kind, list):
        return value in kind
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
