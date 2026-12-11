"""Relationships on the map: what a company sells and who it deals with, each a dated Variable.

A relationship is a Variable written by a feature run. It is linked `about` its subject, the company it was
read from, and `with` its other end when that is a record: the customer, the holder, the target. Its `set`
attribute names the feature definition it was written under, `kind` says what the other end is to the subject,
and `key` is the kind and the other end, which is its identity among its subject's relationships. A change is a
new version linked `updates` the one before, and an end is a version with `retired: true`, so the relationships
standing as of a date are the latest version of each key written by then that is not retired: the rule a
driver model's Variables are read by. See docs/map.md.
"""

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Relationship:
    id: str  # The version that stands.
    set: str  # The feature definition it was written under.
    kind: str
    subject_id: str
    subject: str
    other_id: str | None  # The Entity it is linked `with`, if its other end is a record.
    other: str | None
    value: object
    units: str | None
    as_of: str  # The cutoff the standing version was written at.
    text: str
    citations: tuple


def check(store, kind: str, attributes: dict[str, object], current=None) -> None:
    """A Variable naming a definition in `set` is a relationship: it has a kind, a key that starts with the
    kind, and a value that is a number or null. Which definition it names is fixed."""
    named, before = attributes.get("set"), None if current is None else current.attributes.get("set")
    if before is not None and named != before:
        raise ValueError(f"{current.id} is a relationship written under {before}, which stays fixed")
    if named is None:
        return
    if kind != "Variable":
        raise ValueError("only a Variable can be a relationship")
    if attributes.get("feature") is not None:
        raise ValueError("a relationship names its definition in `set`, and a feature's own value names it in "
                         "`feature`: one Variable is not both")
    from .features import read
    try:
        definition = read(store, named) if isinstance(named, str) else None
    except (KeyError, ValueError):
        definition = None
    if definition is None or definition.id != named:
        raise ValueError(f"attributes.set must be a feature definition's full ID, not {named!r}")
    what, key = attributes.get("kind"), attributes.get("key")
    if not isinstance(what, str) or not what.strip() or ":" in what:
        raise ValueError("a relationship needs `kind`, a nonblank string without a colon, such as \"customer\"")
    if not isinstance(key, str) or not key.startswith(what + ":") or not key[len(what) + 1:].strip():
        raise ValueError(f"a relationship's `key` is its kind and its other end, such as \"{what}:ENTITY_ID\"")
    if current is not None and key != current.attributes.get("key"):
        raise ValueError(f"{current.id} is the relationship {current.attributes.get('key')}, which stays fixed")
    value = attributes.get("value")
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise ValueError("a relationship's value is a number, or null when the source gives none")
    if not isinstance(attributes.get("retired", False), bool):
        raise ValueError("retired must be true or false")


def check_link(store, link) -> None:
    """A relationship is about one Entity and with at most one, which its key names; and a subject has one
    standing relationship of a key, so a second is refused unless it `updates` the first."""
    if link.relation not in ("about", "with"):
        return
    start = store.read(link.from_id)
    if start.kind != "Variable" or start.attributes.get("set") is None:
        if link.relation == "with":
            raise ValueError("a `with` link runs from a relationship, a Variable with `set`, to its other end")
        return
    key, db = start.attributes["key"], store._db
    if store.read(link.to_id).kind != "Entity":
        raise ValueError(f"a relationship is linked `{link.relation}` an Entity")
    ends = {relation: [row[0] for row in db.execute(
        "SELECT e.id FROM links l JOIN records e ON e.record_key = l.to_key WHERE l.from_key = ? AND l.relation = ?",
        (store._record_key(start.id), relation))] for relation in ("about", "with")}
    if len(ends[link.relation]) > 1:
        raise ValueError(f"a relationship is linked `{link.relation}` one Entity; {start.id} already is")
    if ends["with"] and key != f"{start.attributes['kind']}:{ends['with'][0]}":
        raise ValueError(f"a relationship with {ends['with'][0]} has the key {start.attributes['kind']}:{ends['with'][0]}")
    if ends["about"] and ends["about"] == ends["with"]:
        raise ValueError("a relationship's other end is not its subject")
    if link.relation != "about":
        return
    row = db.execute(
        f"""SELECT o.id FROM records o JOIN links a ON a.from_key = o.record_key AND a.relation = 'about'
            WHERE a.to_key = ? AND o.kind = 'Variable' AND o.record_key != ?
              AND json_extract(o.attributes, '$.set') = ? AND json_extract(o.attributes, '$.key') = ?
              AND {store._seen('o')}
              AND NOT EXISTS (SELECT 1 FROM links u WHERE u.relation = 'updates' AND u.to_key = o.record_key)
              AND NOT EXISTS (SELECT 1 FROM links u WHERE u.relation = 'updates' AND u.from_key = o.record_key
                              AND u.to_key = ?) LIMIT 1""",
        (store._record_key(link.to_id), store._record_key(start.id), start.attributes["set"], key,
         store._record_key(start.id))).fetchone()
    if row is not None:
        raise ValueError(f"{row[0]} is already the relationship {key} about that subject; patch it, which "
                         "writes a new version, or patch it with retired true if it has ended")


def standing(store, entity_id: str, *, kind: str | None = None, limit: int = 200) -> tuple[Relationship, ...]:
    """The relationships standing for an Entity as of the store's cutoff, from both ends: those it is the
    subject of and those linked `with` it, by subject, kind and other end."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 10000:
        raise ValueError("limit must be an integer from 1 to 10,000")
    entity = store.read(store.resolve_id(entity_id))
    if entity.kind != "Entity":
        raise ValueError(f"{entity.id} is a {entity.kind}, not an Entity")
    key = store._record_key(entity.id)
    seen = f"v.kind = 'Variable' AND json_extract(v.attributes, '$.set') IS NOT NULL AND {store._seen('v')}"
    rows = store._db.execute(
        f"""WITH versions AS (
                SELECT v.record_key, v.id, v.text, v.attributes, v.as_of, a.to_key AS subject_key
                FROM links a JOIN records v ON v.record_key = a.from_key
                WHERE a.to_key = ? AND a.relation = 'about' AND {seen} AND {store._seen('a', link=True)}
                UNION
                SELECT v.record_key, v.id, v.text, v.attributes, v.as_of, a.to_key
                FROM links w JOIN records v ON v.record_key = w.from_key
                JOIN links a ON a.from_key = v.record_key AND a.relation = 'about'
                WHERE w.to_key = ? AND w.relation = 'with' AND {seen} AND {store._seen('w', link=True)}),
            ranked AS (
                SELECT *, row_number() OVER (
                    PARTITION BY subject_key, json_extract(attributes, '$.set'), json_extract(attributes, '$.key')
                    ORDER BY as_of DESC, record_key DESC) AS recency FROM versions)
            SELECT r.id, r.text, r.attributes, r.as_of, s.id AS subject_id, s.text AS subject,
                   o.id AS other_id, o.text AS other
            FROM ranked r JOIN records s ON s.record_key = r.subject_key AND s.kind = 'Entity'
            LEFT JOIN links w ON w.from_key = r.record_key AND w.relation = 'with'
            LEFT JOIN records o ON o.record_key = w.to_key
            WHERE r.recency = 1 AND coalesce(json_extract(r.attributes, '$.retired'), 0) = 0
              AND (? IS NULL OR json_extract(r.attributes, '$.kind') = ?)
            ORDER BY s.text, s.id, json_extract(r.attributes, '$.kind'), o.text, r.record_key LIMIT ?""",
        (key, key, kind, kind, limit)).fetchall()
    found = []
    for row in rows:
        attributes = json.loads(row["attributes"])
        found.append(Relationship(row["id"], attributes["set"], attributes["kind"], row["subject_id"], row["subject"],
                                  row["other_id"], row["other"], attributes.get("value"), attributes.get("units"),
                                  row["as_of"], row["text"], tuple(attributes.get("citations") or ())))
    return tuple(found)
