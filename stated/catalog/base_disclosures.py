"""Publish selected disclosures from a dated filing sample into the existing base definitions."""

from contextlib import closing
from copy import copy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .publishing import _pack
from ..features.disclosures import record_disclosure
from .layers import _seal, _snapshot
from ..storage.store import RecordStore


def _company(store, cik):
    matches = store.list_records(kind="Entity", where={"cik": cik}).records
    if len(matches) != 1 or matches[0].layer != "base":
        raise ValueError(f"expected a single base company for CIK {cik}")
    return matches[0].id


def _write(store, rows):
    dated = copy(store)
    sources = {}
    for row in rows:
        dated.as_of = row["published"][:10]
        source = dated.read(row["source"])
        if (source.layer != "base" or source.kind != "Source"
                or any(source.attributes.get(k) != row[k] for k in ("cik", "published", "accession", "url"))
                or sha256(row["quote"].encode()).hexdigest() != row["sha256"]
                or dated.read_source_text(source.id, start_byte=row["start"], end_byte=row["end"]) != row["quote"]):
            raise ValueError(f"filing identity or passage mismatch for {row['accession']}")
        passage = {"source_id": source.id, "start_byte": row["start"], "end_byte": row["end"]}
        evidence = [passage]
        if "proposal" in row:
            evidence.insert(0, sources[row["cik"], row["proposal"]])
        sources[row["cik"], source.id] = passage
        changes = []
        for member in row["changes"]:
            party = ({"other_id": _company(dated, member["other_cik"])} if "other_cik" in member
                     else {"label": member["label"]})
            changes.append(party | {"attributes": member["attributes"], "text": row["text"], "citations": evidence})
        record_disclosure(dated, row["feature"], _company(dated, row["cik"]), author_id="stated-curated",
                          text=row["text"], changes=changes)


def build(catalog, sample, destination):
    """Use an isolated workspace containing only the existing sealed catalog and a blank staging layer."""
    folder = Path(destination)
    if folder.exists():
        raise ValueError(f"{folder} already exists")
    data = Path(sample).read_bytes()
    rows = json.loads(data)
    if not rows:
        raise ValueError("supply at least one disclosure")
    with TemporaryDirectory(dir=folder.parent) as tmp:
        path = Path(tmp) / "staging.sqlite"
        with RecordStore(catalog, read_only=True) as source, closing(sqlite3.connect(path)) as target:
            source._db.backup(target)
        with RecordStore(path) as store:
            layers = store.layers()
            if len(layers) != 2 or not layers[0].writable or layers[1].name != "base":
                raise ValueError("use a catalog with an empty workspace")
            base = layers[1]
            key, = store._db.execute("SELECT layer_key FROM layers WHERE writable").fetchone()
            for table in ("records", "links"):
                if store._db.execute(f"SELECT 1 FROM {table} WHERE layer_key = ? LIMIT 1", (key,)).fetchone():
                    raise ValueError("use a catalog with an empty workspace")
            _write(store, rows)
            snapshot = _snapshot(store._db, key, exporting=True, base_layer="base")
        change = Path(tmp) / "change.sqlite"
        _seal(snapshot, "base", base.version, change)
        release = Path(tmp) / "release"
        (release / "changes").mkdir(parents=True)
        name, checksum = _pack(change, release, "changes/base")
        release.rename(folder)
    return {"version": base.version, "file": name, "sha256": checksum, "anchor": snapshot.records[-1]["id"],
            "input_sha256": sha256(data).hexdigest(), "readings": len(rows),
            "issuers": len({item["cik"] for item in rows})}
