"""Publish a workspace's own layer as a database file, and attach published files to a workspace.

A standalone file holds one sealed layer. A dependent file also holds a reference manifest
for the records it needs from the installed base; it is meant for attachment only.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from ..utils.dates import _day
from .layer_references import REFERENCE_VERSION, hash_references, references, resolve, write_references


@dataclass(frozen=True)
class LayerExport:
    path: str
    name: str
    version: str
    records: int
    links: int
    sources: int  # Sources whose text the file carries.
    withheld: int  # Sources published without their text (attributes.redistributable is false).
    content_sha256: str


@dataclass(frozen=True)
class LayerAttachment:
    name: str
    version: str
    content_sha256: str
    records: dict[str, int]  # added, updated, removed and kept (dropped upstream but still linked here).
    links: dict[str, int]  # added, updated and removed.
    review: dict[str, list[str]] = field(default_factory=dict)  # What the workspace's own layer should reassess.


@dataclass(frozen=True)
class _Snapshot:
    records: list
    links: list
    contents: list  # id, text_utf8 (None when withheld), text_sha256, withheld, text_bytes.
    passages: list
    contexts: list
    definitions: list
    dependencies: list

    def digest(self) -> str:
        digest = sha256()
        for table in (self.records, self.links, self.passages, self.contexts):
            for row in table:  # Link rows end with layer keys, which are local to a database.
                digest.update(json.dumps(list(row)[:9], ensure_ascii=False).encode("utf-8") + b"\n")
        for row in self.contents:  # Text is identified by its hash whether or not the file carries it.
            digest.update(json.dumps([row["id"], row["text_sha256"], bool(row["withheld"])]).encode("utf-8") + b"\n")
        _hash_definitions(digest, self.definitions)
        hash_references(digest, self.dependencies)
        return digest.hexdigest()


_FEATURE_COLUMNS = """id, key, instructions, type, units, minimum, maximum, categories, formula,
                      replaces, every, starts, author_id, written_at"""


def _definitions(db: sqlite3.Connection, key: int) -> list:
    """Only definitions named by this layer's values or members and their replacement ancestors.
    Formula inputs are themselves values, not whichever instructions now hold their keys."""
    references = db.execute(
        """SELECT DISTINCT json_extract(attributes, '$.feature'), json_extract(attributes, '$.set')
           FROM records WHERE layer_key = ? AND kind = 'Variable'""", (key,))
    pending = {identity for row in references for identity in row if identity is not None}
    if not pending:
        return []
    definitions = db.execute(f"SELECT {_FEATURE_COLUMNS} FROM features ORDER BY feature_key")
    definitions.row_factory = sqlite3.Row
    rows = {row["id"]: row for row in definitions}
    needed = set()
    while pending:
        identity = pending.pop()
        if identity not in rows:
            raise ValueError(f"missing feature definition {identity}")
        needed.add(identity)
        previous = rows[identity]["replaces"]
        if previous and previous not in needed:
            pending.add(previous)
    return [row for identity, row in rows.items() if identity in needed]


def _hash_definitions(digest, definitions):
    for row in sorted(definitions, key=lambda item: item["id"]):
        digest.update(json.dumps(["feature", *row], ensure_ascii=False).encode("utf-8") + b"\n")


def _install_definitions(db: sqlite3.Connection, definitions: list) -> None:
    """Reuse identical definitions. Never replace a workspace's instructions or fork a key."""
    from ..features import EVERY, _check

    columns = [name.strip() for name in _FEATURE_COLUMNS.split(",")]
    for row in definitions:
        values = tuple(row[name] for name in columns)
        held = db.execute(f"SELECT {_FEATURE_COLUMNS} FROM features WHERE id = ?", (row["id"],)).fetchone()
        if held is not None:
            if tuple(held) != values:
                raise ValueError(f"conflicting feature definition {row['id']}")
            continue
        current = db.execute(
            """SELECT id FROM features f WHERE key = ?
               AND NOT EXISTS (SELECT 1 FROM features n WHERE n.replaces = f.id)""", (row["key"],)).fetchall()
        if [item[0] for item in current] != ([row["replaces"]] if row["replaces"] else []):
            raise ValueError(f"conflicting feature key {row['key']!r}")
        _check(row["key"], row["instructions"], row["type"], row["units"], row["minimum"], row["maximum"],
               json.loads(row["categories"]) if row["categories"] is not None else None, row["formula"], row["author_id"])
        if row["every"] is not None:
            if row["every"] not in EVERY:
                raise ValueError(f"invalid schedule for feature {row['id']}")
            _day(row["starts"], "start")
        db.execute(f"INSERT INTO features ({_FEATURE_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   values)


def digest(db: sqlite3.Connection, key: int) -> str:
    """A layer's content hash, as `_Snapshot.digest` gives it, read a row at a time: for a layer too large
    to hold in memory."""
    found = sha256()
    withheld = {row[0] for row in db.execute(
        """SELECT r.id FROM records r WHERE r.layer_key = ? AND (json_type(r.attributes, '$.redistributable') = 'false'
           OR r.record_key IN (SELECT source_key FROM withheld_sources))""", (key,))}
    for query, hidden in (
            ("""SELECT id, kind, text, attributes, author_id, created_by, updated_at, as_of FROM records
                WHERE layer_key = ? ORDER BY record_key""", False),
            ("""SELECT l.id, f.id, t.id, l.relation, l.explanation, l.author_id, l.created_by, l.updated_at, l.as_of
                FROM links l JOIN records f ON f.record_key = l.from_key JOIN records t ON t.record_key = l.to_key
                WHERE l.layer_key = ? ORDER BY l.link_key""", False),
            ("""SELECT r.id, p.ordinal, p.start_byte, p.end_byte FROM passages p
                JOIN records r ON r.record_key = p.source_key WHERE r.layer_key = ? ORDER BY r.id, p.ordinal""", True),
            ("""SELECT r.id, c.title, c.summary, c.author_id, c.updated_at, c.provenance FROM document_context c
                JOIN records r ON r.record_key = c.source_key WHERE r.layer_key = ? ORDER BY r.id""", True)):
        for row in db.execute(query, (key,)):
            if not (hidden and row[0] in withheld):
                found.update(json.dumps(list(row), ensure_ascii=False).encode("utf-8") + b"\n")
    for row in db.execute(
            """SELECT r.id, s.text_sha256, json_type(r.attributes, '$.redistributable') = 'false'
               FROM source_content s JOIN records r ON r.record_key = s.source_key WHERE r.layer_key = ?
               UNION ALL
               SELECT r.id, w.text_sha256, 1 FROM withheld_sources w JOIN records r ON r.record_key = w.source_key
               WHERE r.layer_key = ? ORDER BY 1""", (key, key)):
        found.update(json.dumps([row[0], row[1], bool(row[2])]).encode("utf-8") + b"\n")
    _hash_definitions(found, _definitions(db, key))
    hash_references(found, references(db, key))
    return found.hexdigest()


def _snapshot(db: sqlite3.Connection, key: int, *, exporting=False, base_layer=None, carry_updates=False) -> _Snapshot:
    """Read one layer's rows in a consistent order, with Source text withheld where marked."""
    db.execute("BEGIN")
    try:
        definitions = _definitions(db, key)
        # An additive change to the base can update a value the reader already holds.
        # Carry that one predecessor verbatim so older readers can resolve the link.
        prior = []
        if carry_updates:
            if not exporting or base_layer != "base":
                raise ValueError("only a base change can carry earlier values")
            prior = db.execute(
                """SELECT id, kind, text, attributes, author_id, created_by, updated_at, as_of
                   FROM records WHERE kind='Variable' AND layer_key=(SELECT layer_key FROM layers
                     WHERE name='base' AND NOT writable) AND record_key IN
                     (SELECT to_key FROM links WHERE layer_key=? AND relation='updates')
                   ORDER BY record_key""", (key,)).fetchall()
        dependencies = references(db, key, exporting=exporting, base_layer=base_layer, carried=prior)
        records = prior + db.execute(
            """SELECT id, kind, text, attributes, author_id, created_by, updated_at, as_of FROM records
               WHERE layer_key = ? ORDER BY record_key""", (key,)).fetchall()
        links = db.execute(
            """SELECT l.id, f.id AS from_id, t.id AS to_id, l.relation, l.explanation, l.author_id,
                      l.created_by, l.updated_at, l.as_of, f.layer_key AS from_layer, t.layer_key AS to_layer
               FROM links l JOIN records f ON f.record_key = l.from_key JOIN records t ON t.record_key = l.to_key
               WHERE l.layer_key = ? ORDER BY l.link_key""", (key,)).fetchall()
        contents = db.execute(
            """SELECT r.id, s.text_utf8, s.text_sha256,
                      json_type(r.attributes, '$.redistributable') = 'false' AS withheld,
                      length(s.text_utf8) AS text_bytes
               FROM source_content s JOIN records r ON r.record_key = s.source_key WHERE r.layer_key = ?
               UNION ALL
               SELECT r.id, NULL, w.text_sha256, 1, w.text_bytes
               FROM withheld_sources w JOIN records r ON r.record_key = w.source_key WHERE r.layer_key = ?
               ORDER BY 1""", (key, key)).fetchall()
        withheld = {row["id"] for row in contents if row["withheld"]}
        # Passages and context describe text the file does not carry; a workspace supplying the text rebuilds them.
        passages = [row for row in db.execute(
            """SELECT r.id, p.ordinal, p.start_byte, p.end_byte FROM passages p
               JOIN records r ON r.record_key = p.source_key
               WHERE r.layer_key = ? ORDER BY r.id, p.ordinal""", (key,)) if row["id"] not in withheld]
        contexts = [row for row in db.execute(
            """SELECT r.id, c.title, c.summary, c.author_id, c.updated_at, c.provenance FROM document_context c
               JOIN records r ON r.record_key = c.source_key WHERE r.layer_key = ? ORDER BY r.id""", (key,))
            if row["id"] not in withheld]
    finally:
        db.execute("COMMIT")
    return _Snapshot(records, links, contents, passages, contexts, definitions, dependencies)


def export_layer(store, path: str | Path, *, version: str, base_layer: str | None = None) -> LayerExport:
    if not isinstance(version, str) or not version.strip():
        raise ValueError("version must be a nonblank string")
    path = Path(path)
    if path.exists():
        raise ValueError(f"{path} already exists; published files are never overwritten")
    own = store._db.execute("SELECT layer_key, name FROM layers WHERE writable = 1").fetchone()
    if own is None:
        raise ValueError("this database has no writable layer to export")
    key, name = own["layer_key"], own["name"]
    snapshot = _snapshot(store._db, key, exporting=True, base_layer=base_layer)
    return _seal(snapshot, name, version, path)


def _seal(snapshot: _Snapshot, name: str, version: str, path: Path) -> LayerExport:
    from ..storage.store import RecordStore

    if path.exists():
        raise ValueError(f"{path} already exists; published files are never overwritten")
    content_sha256 = snapshot.digest()
    exported_at = datetime.now(UTC).isoformat()
    with RecordStore(path, layer=name) as out:
        with out._db:
            out._db.execute("BEGIN IMMEDIATE")
            _install_definitions(out._db, snapshot.definitions)
            write_references(out._db, snapshot.dependencies, exported_at)
            _write_rows(out._db, 1, snapshot)
            out._db.execute("UPDATE layers SET writable = 0, version = ?, content_sha256 = ?, exported_at = ? WHERE layer_key = 1",
                            (version, content_sha256, exported_at))
    withheld = sum(bool(row["withheld"]) for row in snapshot.contents)
    return LayerExport(str(path), name, version, len(snapshot.records), len(snapshot.links),
                       len(snapshot.contents) - withheld, withheld, content_sha256)


def _write_rows(db: sqlite3.Connection, key: int, snapshot: _Snapshot) -> None:
    """Insert a snapshot into an empty layer whose key is `key`, verbatim."""
    key_of = "(SELECT record_key FROM records WHERE id = ?)"
    db.executemany(
        f"""INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, {key})""", (tuple(row) for row in snapshot.records))
    db.executemany(f"INSERT INTO source_content (source_key, text_utf8, text_sha256) VALUES ({key_of}, ?, ?)",
                   ((row["id"], row["text_utf8"], row["text_sha256"]) for row in snapshot.contents
                    if not row["withheld"]))
    db.executemany(f"INSERT INTO withheld_sources (source_key, text_sha256, text_bytes) VALUES ({key_of}, ?, ?)",
                   ((row["id"], row["text_sha256"], row["text_bytes"]) for row in snapshot.contents if row["withheld"]))
    # Citations were indexed before their sources' text existed; the update trigger re-derives them.
    db.execute(f"""UPDATE records SET attributes = attributes
                   WHERE layer_key = {key} AND json_type(attributes, '$.citations') = 'array'""")
    db.executemany(f"INSERT INTO passages (source_key, ordinal, start_byte, end_byte) VALUES ({key_of}, ?, ?, ?)",
                   (tuple(row) for row in snapshot.passages))
    db.executemany(
        f"""INSERT INTO document_context (source_key, title, summary, author_id, updated_at, provenance)
            VALUES ({key_of}, ?, ?, ?, ?, ?)""", (tuple(row) for row in snapshot.contexts))
    db.executemany(
        f"""INSERT INTO links (id, from_key, to_key, relation, explanation, author_id, created_by,
            updated_at, as_of, layer_key) VALUES (?, {key_of}, {key_of}, ?, ?, ?, ?, ?, ?, {key})""",
        (tuple(row)[:9] for row in snapshot.links))


def _open_published(path: str | Path):
    """A published layer file opened read-only, with its manifest row."""
    from ..storage.store import _SCHEMA_VERSION

    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    published = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None)
    published.row_factory = sqlite3.Row
    try:
        if published.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
            raise ValueError(f"{path} does not use schema format {_SCHEMA_VERSION}")
        manifests = published.execute(
            "SELECT layer_key, name, version, writable, content_sha256, keyword_index, catalog FROM layers").fetchall()
        if len(manifests) == 2:
            manifests = [row for row in manifests if row["writable"] or row["content_sha256"] is not None
                         or row["version"] != REFERENCE_VERSION]
        if len(manifests) != 1 or manifests[0]["writable"] or not manifests[0]["content_sha256"]:
            raise ValueError(f"{path} is not a published layer file: it must hold exactly one sealed layer")
    except BaseException:
        published.close()
        raise
    return published, manifests[0]


def attach_layer(store, path: str | Path) -> LayerAttachment:
    """Attach a published file as a read-only layer, or bring an attached layer to the file's version.

    Records keep their keys across versions, so the workspace's links and citations to them stay valid.
    Records the new version no longer holds are removed unless the workspace still links to them.
    """
    published, manifest = _open_published(path)
    try:
        snapshot = _snapshot(published, manifest["layer_key"])
    finally:
        published.close()
    if snapshot.digest() != manifest["content_sha256"]:
        raise ValueError(f"{path} does not match its manifest hash; the file is altered or corrupt")
    name, version = manifest["name"], manifest["version"]
    if any(target == name for target, *_ in snapshot.dependencies):
        raise ValueError(f"{path} is a change to {name}, use pull to apply it")

    db = store._db
    with db:
        db.execute("BEGIN IMMEDIATE")
        own = db.execute("SELECT layer_key, name FROM layers WHERE writable = 1").fetchone()
        if own is None or own["name"] == name:
            raise ValueError(f"a layer named {name!r} is this workspace's own layer")
        resolve(db, snapshot.dependencies)
        _install_definitions(db, snapshot.definitions)
        existing = db.execute("SELECT layer_key, version, content_sha256 FROM layers WHERE name = ?", (name,)).fetchone()
        if existing and existing["version"] == version and existing["content_sha256"] == manifest["content_sha256"]:
            return LayerAttachment(name, version, manifest["content_sha256"],
                                   {"added": 0, "updated": 0, "removed": 0, "kept": 0},
                                   {"added": 0, "updated": 0, "removed": 0})
        if existing is None:
            key = db.execute("INSERT INTO layers (name, version, writable, keyword_index, catalog) VALUES (?, ?, 0, ?, ?)",
                             (name, version, manifest["keyword_index"], manifest["catalog"])).lastrowid
        else:
            key = existing["layer_key"]
        ids = json.dumps([row["id"] for row in snapshot.records])
        elsewhere = db.execute(
            """SELECT count(*) FROM records WHERE layer_key != ? AND id IN (SELECT value FROM json_each(?))""",
            (key, ids)).fetchone()[0]
        if elsewhere:
            raise ValueError(f"{elsewhere} records in {path} already exist in other layers of this workspace")
        # The attached layer accepts writes only inside this transaction.
        db.execute("UPDATE layers SET writable = 0")
        db.execute("UPDATE layers SET writable = 1 WHERE layer_key = ?", (key,))
        try:
            result = _apply(db, key, own["layer_key"], snapshot) if existing else _first(db, key, snapshot)
            db.execute("UPDATE layers SET version = ?, content_sha256 = ?, exported_at = ? WHERE layer_key = ?",
                       (version, manifest["content_sha256"], datetime.now(UTC).isoformat(), key))
        finally:
            db.execute("UPDATE layers SET writable = 0")
            db.execute("UPDATE layers SET writable = 1 WHERE layer_key = ?", (own["layer_key"],))
        # The workspace's citations of this layer's sources follow the text now available.
        db.execute("""UPDATE records SET attributes = attributes
                      WHERE layer_key = ? AND json_type(attributes, '$.citations') = 'array'""", (own["layer_key"],))
    return LayerAttachment(name, version, manifest["content_sha256"], *result)


def _first(db: sqlite3.Connection, key: int, snapshot: _Snapshot):
    _write_rows(db, key, snapshot)
    return ({"added": len(snapshot.records), "updated": 0, "removed": 0, "kept": 0},
            {"added": len(snapshot.links), "updated": 0, "removed": 0}, {})


def _apply(db: sqlite3.Connection, key: int, own_key: int, snapshot: _Snapshot):
    """Bring an attached layer to a new version in place, keeping record keys."""
    key_of = "(SELECT record_key FROM records WHERE id = ?)"
    current = {row["id"]: row for row in db.execute(
        "SELECT id, kind, text, attributes, author_id, created_by, updated_at, as_of FROM records WHERE layer_key = ?",
        (key,))}
    incoming = {row["id"]: row for row in snapshot.records}
    changed = [row["id"] for row in snapshot.records
               if row["id"] in current and tuple(current[row["id"]]) != tuple(row)]
    db.executemany(
        """UPDATE records SET kind = ?, text = ?, attributes = ?, author_id = ?, created_by = ?, updated_at = ?,
           as_of = ? WHERE id = ?""",
        ((row["kind"], row["text"], row["attributes"], row["author_id"], row["created_by"], row["updated_at"],
          row["as_of"], row["id"]) for row in snapshot.records if row["id"] in changed))
    db.executemany(
        f"""INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, {key})""", (tuple(row) for row in snapshot.records
                                                       if row["id"] not in current))
    # Links: replace by ID; endpoints resolve against the whole workspace.
    old_links = {row["id"]: row for row in db.execute(
        """SELECT l.id, f.id AS from_id, t.id AS to_id, l.relation, l.explanation, l.author_id, l.created_by,
                  l.updated_at, l.as_of FROM links l JOIN records f ON f.record_key = l.from_key
           JOIN records t ON t.record_key = l.to_key WHERE l.layer_key = ?""", (key,))}
    new_links = {row["id"]: tuple(row)[:9] for row in snapshot.links}
    db.executemany("DELETE FROM links WHERE id = ?", ((i,) for i in old_links if i not in new_links))
    links_updated = [i for i, row in new_links.items() if i in old_links and tuple(old_links[i]) != row]
    db.executemany(
        f"""UPDATE links SET from_key = {key_of}, to_key = {key_of}, relation = ?, explanation = ?, author_id = ?,
            created_by = ?, updated_at = ?, as_of = ? WHERE id = ?""",
        ((*new_links[i][1:], i) for i in links_updated))
    db.executemany(
        f"""INSERT INTO links (id, from_key, to_key, relation, explanation, author_id, created_by,
            updated_at, as_of, layer_key) VALUES (?, {key_of}, {key_of}, ?, ?, ?, ?, ?, ?, {key})""",
        (row for i, row in new_links.items() if i not in old_links))
    # Records dropped upstream go unless something in the workspace still points at them.
    dropped = [i for i in current if i not in incoming]
    kept = []
    for record_id in dropped:
        record_key = db.execute("SELECT record_key FROM records WHERE id = ?", (record_id,)).fetchone()[0]
        if db.execute("""SELECT 1 FROM links WHERE from_key = ? OR to_key = ?
                         UNION ALL SELECT 1 FROM citations WHERE source_key = ?
                         UNION ALL SELECT 1 FROM feature_checks WHERE value_key = ? LIMIT 1""",
                      (record_key, record_key, record_key, record_key)).fetchone():
            kept.append(record_id)
            continue
        _drop_text(db, record_key)
        db.execute("DELETE FROM citations WHERE record_key = ?", (record_key,))
        db.execute("DELETE FROM withheld_sources WHERE source_key = ?", (record_key,))
        db.execute("DELETE FROM records WHERE record_key = ?", (record_key,))
    # Source text is fixed per Source: new text arrives, withdrawn text leaves, changed text is refused.
    had_text = {row["id"]: (row["record_key"], row["text_sha256"]) for row in db.execute(
        """SELECT r.id, r.record_key, s.text_sha256 FROM source_content s JOIN records r ON r.record_key = s.source_key
           WHERE r.layer_key = ?""", (key,))}
    with_text = {row["id"]: row["text_sha256"] for row in snapshot.contents if not row["withheld"]}
    for record_id, (record_key, digest) in had_text.items():
        if record_id in with_text and with_text[record_id] != digest:
            raise ValueError(f"Source {record_id} text differs from the attached copy; source text is fixed")
        if record_id not in with_text:
            _drop_text(db, record_key)
    db.execute(f"DELETE FROM withheld_sources WHERE source_key IN (SELECT record_key FROM records WHERE layer_key = {key})")
    db.executemany(f"INSERT INTO source_content (source_key, text_utf8, text_sha256) VALUES ({key_of}, ?, ?)",
                   ((row["id"], row["text_utf8"], row["text_sha256"]) for row in snapshot.contents
                    if not row["withheld"] and row["id"] not in had_text))
    db.executemany(f"INSERT INTO withheld_sources (source_key, text_sha256, text_bytes) VALUES ({key_of}, ?, ?)",
                   ((row["id"], row["text_sha256"], row["text_bytes"]) for row in snapshot.contents if row["withheld"]))
    # Citations follow current attributes and available text; the workspace's own are re-derived by the caller.
    db.execute(f"""UPDATE records SET attributes = attributes
                   WHERE layer_key = {key} AND json_type(attributes, '$.citations') = 'array'""")
    db.execute(f"""DELETE FROM passages WHERE source_key IN (SELECT record_key FROM records WHERE layer_key = {key})""")
    db.executemany(f"INSERT INTO passages (source_key, ordinal, start_byte, end_byte) VALUES ({key_of}, ?, ?, ?)",
                   (tuple(row) for row in snapshot.passages))
    db.execute(f"""DELETE FROM document_context WHERE source_key IN
                   (SELECT record_key FROM records WHERE layer_key = {key})""")
    db.executemany(
        f"""INSERT INTO document_context (source_key, title, summary, author_id, updated_at, provenance)
            VALUES ({key_of}, ?, ?, ?, ?, ?)""", (tuple(row) for row in snapshot.contexts))
    review = _review(db, own_key, changed)
    if kept:
        review["removed_upstream_but_linked"] = sorted(kept)
    return ({"added": len(incoming) - (len(current) - len(dropped)), "updated": len(changed), "removed": len(dropped) - len(kept),
             "kept": len(kept)},
            {"added": len([i for i in new_links if i not in old_links]), "updated": len(links_updated),
             "removed": len([i for i in old_links if i not in new_links])}, review)


def _review(db: sqlite3.Connection, own_key: int, changed: list[str]) -> dict[str, list[str]]:
    """What the workspace's own layer should reassess: its links whose end in the layer changed or was retired."""
    review = {}
    if changed:
        linked = db.execute(
            f"""SELECT DISTINCT r.id, coalesce(json_extract(r.attributes, '$.status') IN ('superseded', 'retracted'), 0) AS retired
                FROM records r JOIN links l ON r.record_key IN (l.from_key, l.to_key)
                WHERE l.layer_key = {own_key} AND r.id IN (SELECT value FROM json_each(?)) ORDER BY r.id""",
            (json.dumps(changed),)).fetchall()
        for name, flag in (("retired_linked_records", 1), ("changed_linked_records", 0)):
            if ids := [row["id"] for row in linked if row["retired"] == flag]:
                review[name] = ids
    return review


def apply_changes(store, path: str | Path, *, follows: str, anchor: str | None = None) -> LayerAttachment:
    """Bring an attached layer forward by a change file, a document at a time.

    A change file is a published layer file that holds only what is new or changed since the version it
    `follows`, with any record its links need, such as a new document's company. Records the layer lacks
    are added with their text, passages and embeddings. One it holds is rewritten only when its kind, text
    or attributes differ, and its document text, which is fixed, is never replaced. Nothing is removed, and
    nothing already held is read again, so a day's documents join a very large layer in seconds.

    A catalog takes the same change files as the layer it names: each new document is added by its record,
    hash and length, and its text, passages and embeddings are left in the file.
    """
    if not isinstance(follows, str) or not follows.strip():
        raise ValueError("follows must be the version the change file was made to follow")
    published, manifest = _open_published(path)
    try:
        published.execute("BEGIN")
        if digest(published, manifest["layer_key"]) != manifest["content_sha256"]:
            raise ValueError(f"{path} does not match its manifest hash; the file is altered or corrupt")
        name, version = manifest["name"], manifest["version"]
        db = store._db
        with db:
            db.execute("BEGIN IMMEDIATE")
            own = db.execute("SELECT layer_key FROM layers WHERE writable = 1").fetchone()
            layer = db.execute("SELECT layer_key, version, content_sha256, catalog FROM layers WHERE name = ? AND writable = 0",
                               (name,)).fetchone()
            if own is None or layer is None:
                raise ValueError(f"this workspace has no attached layer named {name!r} to bring forward")
            if layer["version"] != follows:
                raise ValueError(f"{path} follows version {follows} of {name}, and this workspace holds {layer['version']}")
            if anchor is not None:
                # Filling in readings for a past filing day must never roll back
                # the current day or overwrite newer data.
                if name != "base" or not published.execute(
                        "SELECT 1 FROM records WHERE layer_key = ? AND id = ? AND kind = 'Variable'",
                        (manifest["layer_key"], anchor)).fetchone():
                    raise ValueError(f"{path} lacks the listed base reading {anchor}")
                version = follows
            resolve(db, references(published, manifest["layer_key"]))
            _install_definitions(db, _definitions(published, manifest["layer_key"]))
            key = layer["layer_key"]
            space, theirs = (c.execute("SELECT model, dimensions FROM vector_space").fetchone() for c in (db, published))
            if layer["catalog"]:
                pass  # A catalog holds no vectors, so it has no vector space to keep.
            elif theirs is not None and space is None:
                db.execute("INSERT INTO vector_space (space, model, dimensions) VALUES (1, ?, ?)", tuple(theirs))
            elif theirs is not None and tuple(space) != tuple(theirs):
                raise ValueError(f"{path} holds embeddings of {theirs['model']}, and this workspace holds {space['model']}")
            db.execute("UPDATE layers SET writable = 0")  # The layer accepts writes only inside this transaction.
            db.execute("UPDATE layers SET writable = 1 WHERE layer_key = ?", (key,))
            try:
                records, changed = _add_records(db, published, key, path, manifest["layer_key"], catalog=bool(layer["catalog"]))
                links = _add_links(db, published, key, manifest["layer_key"])
                if anchor is not None and (changed or links["updated"]):
                    raise ValueError(f"{path} would overwrite existing base records or links")
                chained = sha256(f"{layer['content_sha256']}\n{manifest['content_sha256']}".encode()).hexdigest()
                db.execute("UPDATE layers SET version = ?, content_sha256 = ?, exported_at = ? WHERE layer_key = ?",
                           (version, chained, datetime.now(UTC).isoformat(), key))
            finally:
                db.execute("UPDATE layers SET writable = 0")
                db.execute("UPDATE layers SET writable = 1 WHERE layer_key = ?", (own["layer_key"],))
            review = _review(db, own["layer_key"], changed)
    finally:
        published.close()
    return LayerAttachment(name, version, chained, records, links, review)


def _add_records(db: sqlite3.Connection, published: sqlite3.Connection, key: int, path, published_key, *,
                 catalog: bool = False) -> tuple[dict[str, int], list[str]]:
    """Add the change file's records the layer lacks, each Source with its text, and rewrite those that differ.
    Into a catalog, a Source goes with the hash and length of its text and nothing else of it."""
    added, changed, touched = 0, [], []
    for row in published.execute(
            """SELECT record_key, id, kind, text, attributes, author_id, created_by, updated_at, as_of
               FROM records WHERE layer_key = ? ORDER BY record_key""", (published_key,)):
        held = db.execute("SELECT record_key, layer_key, kind, text, attributes FROM records WHERE id = ?", (row["id"],)).fetchone()
        text = published.execute("SELECT text_utf8, text_sha256, length(text_utf8) AS text_bytes FROM source_content WHERE source_key = ?",
                                 (row["record_key"],)).fetchone()
        if held is None:
            mine = db.execute(
                """INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (*tuple(row)[1:9], key)).lastrowid
            added += 1
            if text is not None and catalog:
                db.execute("INSERT INTO withheld_sources (source_key, text_sha256, text_bytes) VALUES (?, ?, ?)", (mine, *text[1:]))
                touched.append((mine,))
                continue
            if text is not None:
                db.execute("INSERT INTO source_content (source_key, text_utf8, text_sha256) VALUES (?, ?, ?)", (mine, *text[:2]))
            for withheld in published.execute("SELECT text_sha256, text_bytes FROM withheld_sources WHERE source_key = ?", (row["record_key"],)):
                db.execute("INSERT INTO withheld_sources (source_key, text_sha256, text_bytes) VALUES (?, ?, ?)", (mine, *withheld))
            for passage in published.execute(
                    """SELECT p.ordinal, p.start_byte, p.end_byte, v.vector FROM passages p
                       LEFT JOIN passage_vectors v ON v.passage_key = p.passage_key WHERE p.source_key = ? ORDER BY p.ordinal""",
                    (row["record_key"],)):
                passage_key = db.execute("INSERT INTO passages (source_key, ordinal, start_byte, end_byte) VALUES (?, ?, ?, ?)",
                                         (mine, *tuple(passage)[:3])).lastrowid
                if passage["vector"] is not None:
                    db.execute("INSERT INTO passage_vectors (passage_key, vector) VALUES (?, ?)", (passage_key, passage["vector"]))
            for context in published.execute(
                    "SELECT title, summary, author_id, updated_at, provenance FROM document_context WHERE source_key = ?", (row["record_key"],)):
                db.execute("""INSERT INTO document_context (source_key, title, summary, author_id, updated_at, provenance)
                              VALUES (?, ?, ?, ?, ?, ?)""", (mine, *tuple(context)))
        elif held["layer_key"] != key:
            raise ValueError(f"record {row['id']} in {path} already exists in another layer of this workspace")
        else:
            mine = held["record_key"]
            had = db.execute("SELECT text_sha256 FROM source_text WHERE source_key = ?", (mine,)).fetchone()
            if text is not None and had is not None and had[0] != text["text_sha256"]:
                raise ValueError(f"Source {row['id']} text differs from the attached copy; source text is fixed")
            if tuple(held)[2:] == (row["kind"], row["text"], row["attributes"]):
                continue  # Repeated for a link's sake, or unchanged: left as it is, stamps and all.
            db.execute("""UPDATE records SET kind = ?, text = ?, attributes = ?, author_id = ?, created_by = ?, updated_at = ?,
                          as_of = ? WHERE record_key = ?""", (*tuple(row)[2:9], mine))
            changed.append(row["id"])
        touched.append((mine,))
    # A record written before the Source it cites has its citations indexed now that the text is here.
    db.executemany("""UPDATE records SET attributes = attributes
                      WHERE record_key = ? AND json_type(attributes, '$.citations') = 'array'""", touched)
    return {"added": added, "updated": len(changed), "removed": 0, "kept": 0}, changed


def _add_links(db: sqlite3.Connection, published: sqlite3.Connection, key: int, published_key) -> dict[str, int]:
    added = updated = 0
    for row in published.execute(
            """SELECT l.id, f.id, t.id, l.relation, l.explanation, l.author_id, l.created_by, l.updated_at, l.as_of
               FROM links l JOIN records f ON f.record_key = l.from_key JOIN records t ON t.record_key = l.to_key
               WHERE l.layer_key = ? ORDER BY l.link_key""", (published_key,)):
        ends = [db.execute("SELECT record_key FROM records WHERE id = ?", (end,)).fetchone()[0] for end in row[1:3]]
        held = db.execute("SELECT from_key, to_key, relation, explanation, layer_key FROM links WHERE id = ?", (row[0],)).fetchone()
        if held is None:
            db.execute("""INSERT INTO links (id, from_key, to_key, relation, explanation, author_id, created_by,
                          updated_at, as_of, layer_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (row[0], *ends, *row[3:], key))
            added += 1
        elif held["layer_key"] != key:
            raise ValueError(f"link {row[0]} already exists in another layer of this workspace")
        elif tuple(held)[:4] != (*ends, row[3], row[4]):
            db.execute("""UPDATE links SET from_key = ?, to_key = ?, relation = ?, explanation = ?, author_id = ?,
                          created_by = ?, updated_at = ?, as_of = ? WHERE id = ?""", (*ends, *row[3:], row[0]))
            updated += 1
    return {"added": added, "updated": updated, "removed": 0}


def _drop_text(db: sqlite3.Connection, source_key: int) -> None:
    """Remove a Source's text and everything derived from it, in dependency order. Citations into it stay:
    they belong to the Source, and its hash and length are still known."""
    for table, column in (("document_context", "source_key"),
                          ("passages", "source_key"), ("source_content", "source_key")):
        db.execute(f"DELETE FROM {table} WHERE {column} = ?", (source_key,))
