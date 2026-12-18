"""Project saved feature values and their evidence times onto the requested cutoffs."""

from collections.abc import Iterable
import json

from ..utils.dates import _day, _source_time, _today
from .definitions import FeatureDefinition, FeatureTable, list_definitions, read, scheduled_dates
from .relationships import _members


def selected(store, features) -> dict[str, FeatureDefinition]:
    """Definitions by ID: each named by key (its current definition) or ID, or every current one; one per key."""
    if features is None:
        chosen = list_definitions(store)
    else:
        if isinstance(features, (str, bytes)) or not isinstance(features, Iterable):
            raise ValueError("features must be a list of keys or definition IDs, or None")
        features = tuple(features)
        if not features or any(not isinstance(f, str) or not f for f in features):
            raise ValueError("features must be a nonempty list of keys or definition IDs")
        chosen = [read(store, f) for f in dict.fromkeys(features)]
    keys = [d.key for d in chosen]
    if len(set(keys)) != len(keys):
        raise ValueError("name one definition per key")
    return {d.id: d for d in chosen}


def _available(store, value_key: int, day: str, *, standing=None) -> str | None:
    """Latest evidence time for this version. Follow its inputs, never the value it updates."""
    pending, visited, latest = [value_key], set(), None
    while pending:
        key = pending.pop()
        if key in visited:
            continue
        visited.add(key)
        record = store._db.execute(
            """SELECT r.kind, r.attributes, r.as_of, f.id, f.type, f.categories
               FROM records r LEFT JOIN features f ON f.id = json_extract(r.attributes, '$.feature')
               WHERE r.record_key = ?""", (key,)).fetchone()
        if record["kind"] == "Source":
            instant = _source_time(json.loads(record["attributes"]))
            if instant is None or instant.date().isoformat() > day:
                return None
            if latest is None or instant > latest:
                latest = instant
            continue

        attributes = json.loads(record["attributes"])
        # A filing that selected an 8-K can arrive later than the quoted passages.
        stamps = []
        if attributes.get("key") == "acquisition_filings":
            for event in attributes.get("events", ()):
                if "trigger" in event:
                    stamps.append(event["trigger"]["published"])
        if "imported" in attributes:
            stamps.append(attributes.get("available"))
        for stamp in stamps:
            instant = _source_time({"published": stamp})
            if instant is None or instant.date().isoformat() > day:
                return None
            if latest is None or instant > latest:
                latest = instant
        # Citations are indexed even when the document is held remotely. A supported_by link
        # may remain after citations are replaced, so prefer the current citations when present.
        inputs = [row[0] for row in store._db.execute(
            """SELECT source_key FROM citations WHERE record_key = :key
               UNION SELECT to_key FROM links WHERE from_key = :key AND as_of <= :day
                 AND (relation = 'depends_on' OR (relation = 'supported_by' AND NOT EXISTS
                      (SELECT 1 FROM citations WHERE record_key = :key)))""", {"key": key, "day": day})]
        if key == value_key and standing is not None:
            # An export can already have resolved these members for the root reading.
            inputs.extend(store._record_key(m["id"]) for m in standing)
        elif record["type"] == "count" or (record["type"] == "number" and record["categories"]):
            # A set's quotes live on its members. Use the set at the head's date, including
            # when the head itself is an input to a later formula.
            subject = store._db.execute(
                "SELECT to_key FROM links WHERE from_key = ? AND relation = 'about' AND as_of <= ?",
                (key, record["as_of"])).fetchone()
            if subject:
                inputs.extend(store._record_key(m["id"]) for m in
                              _members(store, record["id"], subject[0], as_of=record["as_of"]))
        if not inputs:
            return None
        pending.extend(inputs)
    return latest.isoformat().replace("+00:00", "Z") if latest is not None else None


def table(store, features, subject_ids, *, start: str, end: str | None, every: str,
          subject_dates=None) -> FeatureTable:
    """One row per subject and date, every day or weekday from `start` to `end` (default: the cutoff, or
    today). For each feature: the latest value dated on or before the date, `KEY_as_of`, the date that value
    is dated (when the feature last changed), `KEY_checked`, the latest date it was read, and `KEY_available`,
    the latest UTC time of the evidence behind that version, when known. Subjects default to
    every Entity with a value of the features."""
    definitions = selected(store, features)
    if every not in ("day", "weekday"):
        raise ValueError("every is day or weekday")
    end = _day(end or store.as_of or _today(), "end")
    start = _day(start, "start")
    if start > end:
        raise ValueError("start must not be after end")
    if store.as_of is not None and end > store.as_of:
        raise ValueError(f"end is after the cutoff {store.as_of}")
    ids = f"json_extract(v.attributes, '$.feature') IN ({','.join('?' * len(definitions))})"
    if subject_ids is None:
        subjects = [(row[0], row[1]) for row in store._db.execute(
            f"""SELECT DISTINCT e.id, e.text FROM records v JOIN links a ON a.from_key = v.record_key
                JOIN records e ON e.record_key = a.to_key WHERE v.kind = 'Variable' AND {ids}
                AND a.relation = 'about' AND e.kind = 'Entity' AND {store._seen('v')} ORDER BY e.text, e.id""",
            tuple(definitions))]
    else:
        if isinstance(subject_ids, (str, bytes)) or not isinstance(subject_ids, Iterable):
            raise ValueError("subject_ids must be a list of Entity IDs")
        records = [store.read(store.resolve_id(s)) for s in dict.fromkeys(subject_ids)]
        if not records or any(r.kind != "Entity" for r in records):
            raise ValueError("subject_ids must name one or more Entities")
        subjects = [(r.id, r.text) for r in records]
    dates = scheduled_dates(every, start, start, end) if subject_dates is None else None
    order = sorted(definitions.values(), key=lambda d: d.key)
    rows = []
    for subject_id, subject in subjects:
        series = []
        for definition in order:
            values = [(row[0], json.loads(row[1]).get("value"), row[2]) for row in store._db.execute(
                f"""SELECT v.as_of, v.attributes, v.record_key FROM records v JOIN links a ON a.from_key = v.record_key
                    WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') = ? AND a.relation = 'about'
                      AND a.to_key = ? AND v.as_of <= ? AND {store._seen('v')} ORDER BY v.as_of, v.record_key""",
                (definition.id, store._record_key(subject_id), end))]
            checks = sorted({row[0] for row in store._db.execute(
                """SELECT c.as_of FROM feature_checks c JOIN records v ON v.record_key = c.value_key
                   JOIN links a ON a.from_key = v.record_key WHERE json_extract(v.attributes, '$.feature') = ?
                   AND a.relation = 'about' AND a.to_key = ? AND c.as_of <= ?""",
                (definition.id, store._record_key(subject_id), end))})
            series.append((values, checks))
        # Resolve evidence once per version that appears in the requested window.
        availability = {}
        cutoffs = dates if subject_dates is None else sorted(subject_dates[subject_id])
        for day in cutoffs:
            if not start <= day <= end:
                raise ValueError("requested date outside the feature table window")
            row = [subject_id, subject, day]
            for values, checks in series:
                known = [v for v in values if v[0] <= day]  # Later versions of a date follow earlier ones.
                if not known:
                    row += [None, None, None, None]
                    continue
                changed, value, key = known[-1]
                if key not in availability:
                    availability[key] = _available(store, key, changed)
                row += [value, changed, max([changed] + [c for c in checks if c <= day]), availability[key]]
            rows.append(tuple(row))
    columns = ("subject_id", "subject", "date") + tuple(
        name for d in order for name in (d.key, f"{d.key}_as_of", f"{d.key}_checked", f"{d.key}_available"))
    return FeatureTable(columns, tuple(rows))
