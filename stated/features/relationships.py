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

from ..utils.dates import _day


@dataclass(frozen=True)
class Relationship:
    id: str  # The version that stands.
    set: str  # The feature definition it was written under.
    kind: str
    subject_id: str
    subject: str
    other_id: str | None  # The Entity it is linked `with`, if its other end is a record.
    other: str | None
    member: str | None  # Its name on the definition's closed list, if it is a member of one.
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
    from .definitions import read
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
    value, member = attributes.get("value"), attributes.get("member")
    if definition.categories is not None and definition.type == "number":  # A set over a closed list.
        from .definitions import fits
        if member not in definition.categories:
            raise ValueError(f"a member of {definition.key} names one of its categories in `member`, not {member!r}")
        if what != definition.key:  # One kind for the whole set, so a member has one key however it is worded.
            raise ValueError(f"a member of {definition.key} has the kind {definition.key!r}, not {what!r}")
        if key != f"{what}:{member}":
            raise ValueError(f"the member {member!r} has the key {what}:{member}")
        if isinstance(value, list) or not fits(definition, value):
            raise ValueError(f"{value!r} is not a value of a member of {definition.key}")
    elif member is not None:
        raise ValueError(f"{definition.key} has no categories, so its relationships have no `member`; link the "
                         "other end `with` its Entity")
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
    if link.relation == "with" and start.attributes.get("member") is not None:
        raise ValueError("a member on a closed list has no other end to be linked `with`")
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


TOLERANCE = 0.005  # How far a head may be from the sum of its members: shares are stated to a decimal or two.


def _members(store, definition_id: str, subject_key: int, ended: bool = False, *,
             as_of: str | None = None) -> list[dict]:
    """The attributes of the relationships standing about a subject under one definition, as the store sees;
    with `ended`, also the latest version of each that has been retired. `as_of` can narrow the cutoff."""
    rows = store._db.execute(
        f"""WITH ranked AS (
                SELECT v.attributes, v.id, v.as_of, row_number() OVER (PARTITION BY json_extract(v.attributes, '$.key')
                                                        ORDER BY v.as_of DESC, v.record_key DESC) AS recency
                FROM links a JOIN records v ON v.record_key = a.from_key
                WHERE a.to_key = ? AND a.relation = 'about' AND v.kind = 'Variable'
                  AND json_extract(v.attributes, '$.set') = ? AND {store._seen('v')} AND {store._seen('a', link=True)}
                  AND (? IS NULL OR (v.as_of <= ? AND a.as_of <= ?)))
            SELECT attributes, id, as_of FROM ranked
            WHERE recency = 1 AND (? OR coalesce(json_extract(attributes, '$.retired'), 0) = 0)
            ORDER BY json_extract(attributes, '$.key')""",
        (subject_key, definition_id, as_of, as_of, as_of, ended)).fetchall()
    return [json.loads(row[0]) | {"id": row[1], "as_of": row[2]} for row in rows]


def members(store, feature: str, subject_id: str, ended: bool = False) -> list[dict]:
    """The members standing about a subject under a feature's definition as of the store's cutoff: each one's
    attributes with its `id` and the date it was written. With `ended`, also the latest version of each
    member that has been retired, which a member that returns must update."""
    from .definitions import read
    return _members(store, read(store, feature).id, store._record_key(store.resolve_id(subject_id)), ended)


def check_head(store, value_id: str) -> None:
    """A feature's own value is the head of its set: over a closed list it is the sum of the members standing
    at its date, and a count that has members is how many stand."""
    head = store.read(value_id)
    named = head.attributes.get("feature") if head.kind == "Variable" else None
    if named is None:
        return
    from .definitions import read
    definition = read(store, named)
    shares = definition.categories is not None and definition.type == "number"
    if not shares and definition.type != "count":
        return
    subject = store._db.execute(
        "SELECT l.to_key FROM links l JOIN records e ON e.record_key = l.to_key AND e.kind = 'Entity' "
        "WHERE l.from_key = ? AND l.relation = 'about'", (store._record_key(head.id),)).fetchone()
    if subject is None:
        return
    members, value = _members(store, definition.id, subject[0]), head.attributes.get("value")
    if not shares and not members:
        return  # A plain count, or a set no member of which was written: see docs/map.md.
    if isinstance(value, list):
        raise ValueError(f"the value of {definition.key}, the head of a set, is one value, not a list")
    if shares:
        total = sum(m["value"] for m in members if m.get("value") is not None)
        if value is None and members:
            raise ValueError(f"{definition.key} is null about this subject, which has {len(members)} standing "
                             "members; retire them, or give the share they cover")
        if value is not None and abs(value - total) > TOLERANCE:
            raise ValueError(f"{definition.key} is {value} and its standing members sum to {round(total, 6)}; "
                             "write the members that changed and retire those that ended, then the value")
    elif value != len(members):
        raise ValueError(f"{definition.key} is {value!r} and {len(members)} of its members stand; write the "
                         "members that changed and retire those that ended, then the value")


def table(store, feature: str, *, entity_id: str | None = None, start: str | None = None, end: str | None = None):
    """Every version of every member written under a feature's definition that the store sees, one to a row,
    by subject, member and date: what a factor or a risk model reads. An end is a row with `ended` true."""
    from .definitions import FeatureTable, read
    definition = read(store, feature)
    start, end = start and _day(start, "start"), end and _day(end, "end")
    subject = None if entity_id is None else store._record_key(store.resolve_id(entity_id))
    cik = "json_extract({}.attributes, '$.cik')"
    # Members never have a feature field. The null entries in records_feature skip all the filing records.
    rows = store._db.execute(
        f"""SELECT s.id, s.text, {cik.format('s')}, json_extract(v.attributes, '$.kind'),
                   json_extract(v.attributes, '$.member'), o.id, o.text, {cik.format('o')}, v.as_of,
                   json_extract(v.attributes, '$.value'), json_extract(v.attributes, '$.units'),
                   coalesce(json_extract(v.attributes, '$.retired'), 0), v.id
            FROM records v JOIN links a ON a.from_key = v.record_key AND a.relation = 'about'
            JOIN records s ON s.record_key = a.to_key AND s.kind = 'Entity'
            LEFT JOIN links w ON w.from_key = v.record_key AND w.relation = 'with'
            LEFT JOIN records o ON o.record_key = w.to_key
            WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') IS NULL
              AND json_extract(v.attributes, '$.set') = ? AND {store._seen('v')}
              AND {store._seen('a', link=True)} AND (? IS NULL OR s.record_key = ?)
              AND (? IS NULL OR v.as_of >= ?) AND (? IS NULL OR v.as_of <= ?)
            ORDER BY s.text, s.id, json_extract(v.attributes, '$.key'), v.as_of, v.record_key""",
        (definition.id, subject, subject, start, start, end, end)).fetchall()
    columns = ("subject_id", "subject", "cik", "feature", "kind", "member", "other_id", "other", "other_cik",
               "date", "value", "units", "ended", "id")
    return FeatureTable(columns, tuple((*row[:3], definition.key, *row[3:11], bool(row[11]), row[12]) for row in rows))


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
                                  row["other_id"], row["other"], attributes.get("member"), attributes.get("value"), attributes.get("units"),
                                  row["as_of"], row["text"], tuple(attributes.get("citations") or ())))
    return tuple(found)
