"""A dependent file uses a second sealed layer for foreign-key targets, never copied into the reader.
Only IDs and identity fingerprints travel. Resolve them before installing any dependent rows."""

from hashlib import sha256
import json


REFERENCE_VERSION = "references-v1"


def _identity(db, layer, identity):
    row = db.execute(
        """SELECT r.kind, r.text, r.attributes, r.as_of, coalesce(s.text_sha256, w.text_sha256),
                  coalesce(length(s.text_utf8), w.text_bytes)
           FROM records r JOIN layers l ON l.layer_key = r.layer_key
           LEFT JOIN source_content s ON s.source_key = r.record_key
           LEFT JOIN withheld_sources w ON w.source_key = r.record_key
           WHERE r.id = ? AND l.name = ? AND NOT l.writable AND l.content_sha256 IS NOT NULL""",
        (identity, layer)).fetchone()
    if not row:
        raise ValueError(f"missing reference {identity} in published base layer {layer!r}")
    kind, text, attributes, day, digest, size = row
    attrs = json.loads(attributes)
    if kind == "Entity":
        fields = [attrs.get("cik"), text if not attrs.get("cik") else None]
    elif kind == "Source" and digest and attrs.get("redistributable") is not False:
        fields = [attrs.get("accession"), attrs.get("document"), attrs.get("published"), day, digest, size]
    else:
        raise ValueError(f"reference {identity} must be a base Entity or redistributable document")
    return kind, sha256(json.dumps(fields).encode()).hexdigest()


def references(db, key, *, base_layer=None, exporting=False, carried=()):
    """Find external endpoints, including citations that have no corresponding support link."""
    targets = db.execute(
        """WITH targets(id) AS (
               SELECT r.id FROM links l LEFT JOIN records r ON r.record_key = l.from_key
                 WHERE l.layer_key = :key AND r.layer_key IS NOT :key
               UNION
               SELECT r.id FROM links l LEFT JOIN records r ON r.record_key = l.to_key
                 WHERE l.layer_key = :key AND r.layer_key IS NOT :key
               UNION
               SELECT cited.id FROM records r JOIN json_each(r.attributes, '$.citations') c
                 LEFT JOIN records cited ON cited.id = json_extract(r.attributes, c.fullkey || '.source_id')
                 WHERE r.layer_key = :key AND cited.layer_key IS NOT :key)
           SELECT id FROM targets ORDER BY id""", {"key": key}).fetchall()
    if any(row[0] is None for row in targets):
        raise ValueError("missing link or citation target in layer")
    if exporting:
        if targets and not base_layer:
            count = db.execute(
                """SELECT count(*) FROM links l JOIN records f ON f.record_key = l.from_key
                   JOIN records t ON t.record_key = l.to_key WHERE l.layer_key = ? AND
                   (f.layer_key != ? OR t.layer_key != ?)""", (key, key, key)).fetchone()[0]
            raise ValueError(f"{count} links reach records in other layers; declare the base with --base-layer")
        external = {identity for identity, in targets}
        for row in carried:
            external.remove(row["id"])
            external.update(c["source_id"] for c in json.loads(row["attributes"]).get("citations", ()))
        return [(base_layer, identity, *_identity(db, base_layer, identity)) for identity in sorted(external)]
    rows = db.execute(
        """SELECT coalesce(json_extract(r.attributes, '$.reference_layer'), l.name),
                  r.id, r.kind, json_extract(r.attributes, '$.identity_sha256')
           FROM layers l JOIN records r ON r.layer_key = l.layer_key
           WHERE l.version = ? AND l.content_sha256 IS NULL AND NOT l.writable ORDER BY r.id""",
        (REFERENCE_VERSION,)).fetchall()
    if [row[1] for row in rows] != [row[0] for row in targets]:
        raise ValueError("undeclared external link or citation in published layer")
    return [tuple(row) for row in rows]


def hash_references(digest, dependencies):
    for row in dependencies:
        digest.update(json.dumps(["reference", *row]).encode() + b"\n")


def resolve(db, dependencies):
    for layer, identity, kind, fingerprint in dependencies:
        if _identity(db, layer, identity) != (kind, fingerprint):
            raise ValueError(f"reference {identity} differs from the installed base layer {layer!r}")


def write_references(db, dependencies, exported_at):
    if not dependencies:
        return
    db.execute("UPDATE layers SET writable = 0")
    # A base update can reference earlier records of the same base. The local
    # placeholder needs a unique SQL name. Only the actual target enters the hash.
    name = dependencies[0][0]
    placeholder = name + "-previous" if db.execute("SELECT 1 FROM layers WHERE name = ?", (name,)).fetchone() else name
    key = db.execute("INSERT INTO layers (name, version, writable) VALUES (?, ?, 1)",
                     (placeholder, REFERENCE_VERSION)).lastrowid
    target = {"reference_layer": name} if placeholder != name else {}
    db.executemany(
        """INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)
           VALUES (?, ?, 'External reference', ?, 'export-layer', 'export-layer', ?, ?, ?)""",
        ((identity, kind, json.dumps({"identity_sha256": fingerprint, **target}), exported_at, exported_at[:10], key)
         for layer, identity, kind, fingerprint in dependencies))
    db.execute("UPDATE layers SET writable = 0")
    db.execute("UPDATE layers SET writable = 1 WHERE layer_key = 1")
