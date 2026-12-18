"""Prepare an additive update for one filing day from published, complete issuer histories."""

from dataclasses import replace
from importlib.resources import files
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .publishing import _hashes, _pack
from .layer_writer import LayerWriter
from .layers import _seal, _snapshot, apply_changes
from .release_import import _bind, _import
from .releases import read_release
from ..storage.store import RecordStore


SEED = files("stated.catalog") / "base.json"


def _selection(store, release, excluded):
    """Compare issuer/date pairs, including any late arrivals since the previous publication."""
    held = {}
    for cik, day in store._db.execute(
            """SELECT json_extract(attributes, '$.published_issuer.cik'), as_of
               FROM records JOIN layers USING (layer_key) WHERE name = 'base' AND kind = 'Variable'
               AND json_extract(attributes, '$.feature') = ?""", (release.definitions[release.key]["id"],)):
        held.setdefault(cik, set()).add(day)
    seen, changed, added = set(), set(), 0
    for row in release.rows:
        cik, day = row["cik"], row["date"]
        if cik in excluded:
            continue
        seen.add((cik, day))
        prior = held.get(cik, set())
        if day not in prior:
            if prior and day < max(prior):
                raise ValueError(f"{release.key} has a backfill inside the history of {cik} on {day}")
            changed.add(cik)
            added += 1
    if any((cik, day) not in seen for cik, days in held.items() for day in days):
        raise ValueError(f"{release.key} omits previously published readings")
    selected = replace(release, rows=[row for row in release.rows if row["cik"] in changed])
    missing = selected.summary()["without_membership"]
    if missing:
        raise ValueError(f"{release.key} missing membership for {missing}")
    return selected, added


def _stage(catalog, releases, path, version):
    """Rebuild only the affected histories, using the original filing IDs and verified text."""
    companies, documents = set(), set()
    for release in releases:
        subjects, sources, others = _bind(catalog._db, release)
        if others:
            raise ValueError(f"{release.key} needs review for cross-issuer evidence: {others[:10]}")
        companies.update(identity for identity, _ in subjects.values())
        documents.update(identity for identity, _ in sources.values())
    writer = LayerWriter(path, name="base", version=version, author_id="stated-published", keyword_index=False)
    try:
        for identity in sorted(companies):
            record = catalog.read(identity)
            writer.entity(identity, record.text, record.attributes)
        for identity in sorted(documents):
            record = catalog.read(identity)
            writer.source(identity, record.text, catalog.read_source_text(identity), about=[], attributes=record.attributes)
    except BaseException:
        writer._store.close()
        raise
    writer.seal()
    with RecordStore(path) as store:
        store.start_own_layer()
        for release in releases:
            _import(store, release)
        key, = store._db.execute("SELECT layer_key FROM layers WHERE writable").fetchone()
        return _snapshot(store._db, key, exporting=True, base_layer="base")


def _read(store, inputs, through, families):
    coverage, releases = [], []
    for family in families:
        if family.get("curated"):
            continue
        key = family["feature"]
        folder = Path(inputs) / key
        hashes = _hashes(folder, None)
        release = read_release(folder)
        if (release.key != key or release.through != through or hashes != _hashes(folder, None)
                or hashes["definition.json"] != family["input_sha256"]["definition.json"]):
            raise ValueError(f"expected a stable {key} release through {through} with the original definitions")
        chosen, count = _selection(store, release, family["excluded_issuers"])
        coverage.append({"feature": key, "new_readings": count, "input_sha256": hashes})
        if count:
            releases.append(chosen)
    return coverage, releases


def build_update(catalog, inputs, destination, *, version):
    """Build from both published families and test the update on a disposable publisher catalog.

    Return the refresh entry for this filing day, or None when neither family added readings.
    The input directory holds a complete bulk release under each feature's name.
    """
    seed = json.loads(SEED.read_bytes())
    through = "-".join(version.split(".")[:3])
    if version <= seed["version"]:
        raise ValueError("the update must follow the combined base")
    folder = Path(destination)
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp, RecordStore(catalog) as store:
        layers = store.layers()
        if (len(layers) != 2 or not layers[0].writable or layers[1].name != "base"
                or layers[1].version != version or not store._db.execute(
                    """SELECT 1 FROM records JOIN layers USING (layer_key)
                       WHERE name = 'base' AND kind = 'Variable' AND id = ?""", (seed["refresh"]["anchor"],)).fetchone()
                or store._db.execute("SELECT 1 FROM records JOIN layers USING (layer_key) WHERE writable LIMIT 1").fetchone()):
            raise ValueError("use a fresh publisher catalog for the target filing day")
        coverage, releases = _read(store, inputs, through, seed["coverage"])
        if not releases:
            return None
        snapshot = _stage(store, releases, Path(temp) / "history.sqlite", version)
        anchor = snapshot.records[-1]["id"]
        if store._db.execute("SELECT 1 FROM records WHERE id = ?", (anchor,)).fetchone():
            raise ValueError("this update is already present in the catalog")
        path = Path(temp) / "change.sqlite"
        _seal(snapshot, "base", version, path)
        result = apply_changes(store, path, follows=version, anchor=anchor)
        (folder / "changes").mkdir(exist_ok=True)
        file, checksum = _pack(path, folder, "changes/base")
        return {"version": version, "file": file, "sha256": checksum, "anchor": anchor,
                "through": through, "coverage": coverage,
                "records_added": result.records["added"], "links_added": result.links["added"]}
