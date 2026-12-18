"""Import a typed scalar feature from dated rows of a stored CSV release."""

from copy import copy
import csv
from datetime import UTC, datetime
import io
import json
import math
from uuid import NAMESPACE_URL, uuid5

from ..utils.dates import _day
from .definitions import check_value


def _stamp(value):
    if isinstance(value, str) and len(value) == 10:
        return _day(value, "publication"), None
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError
        moment = moment.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"expected a date or timestamp with time zone, got {value!r}") from None
    return moment.date().isoformat(), moment


def _availability(stamps):
    day = max(date for date, instant in stamps)
    on_day = [instant for date, instant in stamps if date == day]
    return day, None if None in on_day else max(on_day).isoformat().replace("+00:00", "Z")


def _rows(text):
    """csv.reader counts physical lines, including line breaks inside quoted fields."""
    lines = io.StringIO(text, newline="").readlines()
    reader = csv.reader((line if index else line.removeprefix("\ufeff") for index, line in enumerate(lines)), strict=True)
    next(reader)
    first = reader.line_num
    offset = len("".join(lines[:first]).encode())
    for number, fields in enumerate(reader, 2):
        raw = "".join(lines[first:reader.line_num])
        end = offset + len(raw.rstrip("\r\n").encode())
        yield number, fields, offset, end
        first = reader.line_num
        offset += len(raw.encode())


def _typed(raw, definition, nulls):
    if not raw:
        if nulls == "unknown":
            return None
        raise ValueError("empty value, use nulls=unknown to record an unknown")
    if definition.type in ("number", "count", "boolean"):
        try:
            value = json.loads(raw)
            if isinstance(value, (int, float)) and math.isfinite(value):
                return value
        except (ValueError, OverflowError):
            pass
        raise ValueError(f"invalid {definition.type} value {raw!r}")
    return raw


def _entities(store, identity):
    index = {}
    for record, encoded, visible in store._db.execute(
            """SELECT r.id, r.attributes, v.visible_from FROM records r
               JOIN record_visibility v USING (record_key) WHERE r.kind = 'Entity'"""):
        attributes = json.loads(encoded) | {"id": record}
        keys = tuple(attributes.get(field) for field in identity)
        if all(isinstance(key, str) and key.strip() for key in keys):
            index.setdefault(keys, []).append((record, visible))
    return index


def _write(store, definition, source, number, subject, attributes, author):
    identity = str(uuid5(NAMESPACE_URL, f"stated/table/{source.id}/{number}/{definition.id}"))
    held = store._db.execute("SELECT as_of, attributes FROM records WHERE id = ?", (identity,)).fetchone()
    if held:
        if held["as_of"] != store.as_of or json.loads(held["attributes"]) != attributes:
            raise ValueError("conflicting replay of an imported row")
        return 0
    prior = store._db.execute(
        """SELECT v.id, v.as_of, v.attributes FROM records v JOIN links a ON a.from_key = v.record_key
           WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') = ?
             AND a.to_key = ? AND a.relation = 'about'
           ORDER BY v.as_of DESC, v.record_key DESC LIMIT 1""", (definition.id, store._record_key(subject))).fetchone()
    if prior:
        older = json.loads(prior["attributes"])
        if "imported" not in older:
            raise ValueError("cannot append table rows to a series written by another method")
        if prior["as_of"] >= store.as_of:
            raise ValueError("supply one value per subject per release day in chronological order")
    previous = store._db.execute(
        """SELECT v.id FROM records v JOIN links a ON a.from_key = v.record_key
           WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') = ?
             AND a.to_key = ? AND a.relation = 'about' AND json_extract(v.attributes, '$.period') = ?
           ORDER BY v.as_of DESC, v.record_key DESC LIMIT 1""",
        (definition.id, store._record_key(subject), attributes["period"])).fetchone()
    text = f"{definition.key} for {attributes['period']} from {source.text}, row {number}."
    store._insert_record("Variable", text, store._encode(attributes), author, identity)
    store._link_sources(identity, (source.id,), author)
    if previous:
        store._insert_link(identity, previous[0], "updates", "", author)
    store._refuse_second_value(store._insert_link(identity, subject, "about", "", author))
    return 1


def import_feature(store, feature, source_id, *, author_id, identity, period, value, units=None,
                   published=None, revision=None, nulls="reject", dry_run=False):
    if store.as_of or store.read_only:
        raise ValueError("import a table in a writable workspace without a cutoff")
    if not isinstance(identity, dict) or not identity or not all(isinstance(key, str) and key.strip() for key in identity):
        raise ValueError("identity must map Entity attributes to CSV columns")
    if set(identity) & {"ticker", "tickers"}:
        raise ValueError("use a stable issuer or security identity, resolving tickers at their dates first")
    if nulls not in ("reject", "unknown") or not isinstance(author_id, str) or not author_id.strip():
        raise ValueError("give an author_id and a nulls policy of reject or unknown")
    dated = copy(store)
    with store._db:
        store._db.execute("BEGIN IMMEDIATE")
        source = store.read(source_id)
        definition = store.read_feature(feature)
        if source.kind != "Source" or source.attributes.get("format") != "csv":
            raise ValueError("the source must be an ingested CSV table")
        if definition.formula or definition.every or (definition.type == "number" and definition.categories):
            raise ValueError("use an unscheduled scalar definition without a formula")
        if units != definition.units:
            raise ValueError(f"units must match the definition ({definition.units!r})")
        columns = source.attributes["columns"]
        for column in [*identity.values(), period, value, *[name for name in (published, revision) if name is not None]]:
            if column not in columns:
                raise ValueError(f"unknown table column {column!r}")
        releases = [_stamp(source.attributes[key]) for key in ("published", "retrieved_at") if key in source.attributes]
        if not releases or "published" not in source.attributes:
            raise ValueError("the table needs its publication date")
        subjects = _entities(store, identity)
        seen, added, unchanged = set(), 0, 0
        for number, fields, start, end in _rows(store.read_source_text(source.id)):
            row = dict(zip(columns, fields, strict=True))
            try:
                dated.as_of, available = _availability(releases + ([_stamp(row[published])] if published else []))
                keys = tuple(row[column] for column in identity.values())
                matches = [record for record, day in subjects.get(keys, []) if day <= dated.as_of]
                if len(matches) != 1:
                    raise ValueError(f"expected one visible Entity for {keys}, found {len(matches)}")
                subject = matches[0]
                if (subject, dated.as_of) in seen:
                    raise ValueError(f"duplicate reading for {keys} on {dated.as_of}")
                seen.add((subject, dated.as_of))
                if not row[period].strip() or (revision and not row[revision].strip()):
                    raise ValueError("blank period or revision")
                citation = dated._resolve_citation({"source_id": source.id, "start_byte": start, "end_byte": end})
                locator = {"row": number, "column": value, "subject": subject, "identity": identity,
                           "period_column": period, "published_column": published, "revision_column": revision,
                           "revision": row[revision] if revision else None}
                attrs = {"key": definition.key, "feature": definition.id, "period": row[period], "units": units,
                         "value": _typed(row[value], definition, nulls), "available": available,
                         "imported": locator, "citations": [citation]}
                check_value(attrs, definition)
                written = _write(dated, definition, source, number, subject, attrs, author_id)
                added += written
                unchanged += 1 - written
            except (KeyError, ValueError, OverflowError) as error:
                raise ValueError(f"row {number}: {error}") from None
        if dry_run:
            store._db.rollback()
    return {"feature": definition.key, "source_id": source.id, "dry_run": dry_run,
            "would_add" if dry_run else "added": added, "unchanged": unchanged}
