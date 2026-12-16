"""Build one sealed base and its update from filings and published issuer histories."""

import argparse
from contextlib import closing
from dataclasses import replace
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
from ._sqlite import sqlite3
from tempfile import TemporaryDirectory

from . import demo
from .layers import _open_published, _seal, _snapshot, apply_changes, digest
from .release_import import _import
from .releases import _cik, read_release
from .store import RecordStore


def _instructions(manifest):
    batches, exclusions = [], []
    for coverage in manifest["coverage"]:
        if coverage.get("curated"):
            batches.append("--skyworks")
            continue
        selection = ":" + coverage["cik"] if coverage["cik"] else ""
        batches.append(coverage["feature"] + selection)
        for cik in coverage.get("excluded_issuers", {}):
            exclusions.append(f"--exclude {coverage['feature']}:{cik}")
    batches.extend(exclusions)
    return f"""# Stated base

{manifest["attribution"]}

The build used base version {manifest['version']}. See release.json for input URLs,
coverage and SHA-256 hashes. Keep the matching releases locally under their
feature names, including release.json, definition.json, members.json and the selected
companies/<CIK>.json files or values.parquet for a whole family.
Compare input_sha256 before rebuilding. An --exclude option omits that
issuer's full history from the named family. See excluded_issuers for counts.
If --skyworks is present, use the matching bundled stated/skyworks.json.
Its customer and deal readings are curated examples for one company.

Rebuild with a clean copy of the corresponding base and a new output directory.
Database write times and file hashes can differ between builds.

    python -m stated.base_release base.sqlite rebuilt {' '.join(batches)}
"""


def _skyworks(store):
    """Bind each excerpt to the original document in this base before writing any of the example."""
    data = demo.EXAMPLE.read_bytes()
    example = json.loads(data)
    for cik, (identity, _) in example["companies"].items():
        entity = store.read(identity)
        if entity.kind != "Entity" or entity.attributes.get("cik") != cik:
            raise ValueError(f"wrong base company for CIK {cik}")
    citations = {}
    for name, doc in example["documents"].items():
        identity = doc["original_id"]
        source = store.read(identity)
        if (source.kind != "Source" or source.attributes.get("cik") != example["subject"]
                or any(source.attributes.get(k) != doc[k] for k in ("accession", "url", "published", "form"))
                or store.source_fingerprint(identity)[0] != doc["original_sha256"]):
            raise ValueError(f"wrong base filing or text hash for {identity}")
        start, end = doc["original_start_byte"], doc["original_end_byte"]
        if store.read_source_text(identity, start_byte=start, end_byte=end) != doc["excerpt"]:
            raise ValueError(f"wrong excerpt at byte {start} in {identity}")
        citations[name] = {"source_id": identity, "start_byte": start, "end_byte": end}
    demo._readings(store, example, citations)
    dates = {key: [] for key in example["features"]}
    for row in example["readings"]:
        dates[row["feature"]].append(max(example["documents"][name]["published"][:10] for name in row["evidence"]))
    return {"curated": True, "cik": example["subject"], "source": "stated/skyworks.json",
            "sha256": sha256(data).hexdigest(), "attribution": example["attribution"],
            "companies": 1, "values": len(example["readings"]), "reading_dates": dates}


def _hashes(directory, cik):
    rows = f"companies/{_cik(cik)}.json" if cik is not None else "values.parquet"
    hashes = {}
    for name in ("release.json", "definition.json", "members.json", rows):
        with (Path(directory) / name).open("rb") as file:
            hashes[name] = file_digest(file, "sha256").hexdigest()
    return hashes


def _load(store, batches, skyworks, exclude):
    requests = {}
    for selection in exclude:
        feature, _, cik = selection.partition(":")
        if not feature or _cik(cik) in requests.setdefault(feature, set()):
            raise ValueError("supply each family and excluded CIK once")
        requests[feature].add(cik)
    remaining = set(requests)
    for directory, cik in batches:
        hashes = _hashes(directory, cik)
        release = read_release(directory, cik=cik)
        if hashes != _hashes(directory, cik):
            raise ValueError("published inputs changed while reading the release")
        omitted = {}
        if cik in requests.get(release.key, ()):
            raise ValueError("an excluded issuer cannot be added separately")
        if cik is None and release.key in requests:
            remaining.discard(release.key)
            skip = requests[release.key]
            omitted = {issuer: 0 for issuer in sorted(skip)}
            retained = []
            for row in release.rows:
                if row["cik"] in skip:
                    omitted[row["cik"]] += 1
                else:
                    retained.append(row)
            if not retained or not all(omitted.values()):
                raise ValueError("exclude only present issuers and retain at least one")
            release = replace(release, rows=retained)
        counts = _import(store, release)
        counts.update(excluded_issuers=omitted, input_sha256=hashes)
        if counts["unchanged"] or not counts["added"]:
            raise ValueError("a release batch is empty or overlaps an earlier batch")
        yield counts | {"cik": cik, "source": f"https://data.statedlabs.com/features/{counts['feature']}/"}
    if remaining:
        raise ValueError("exclusions require a matching bulk batch")
    if skyworks:
        yield _skyworks(store)


def _pack(source, folder, prefix):
    path = folder / "packed.gz"
    with source.open("rb") as file, gzip.open(path, "wb", compresslevel=4) as packed:
        shutil.copyfileobj(file, packed, 1 << 20)
    with path.open("rb") as file:
        checksum = file_digest(file, "sha256").hexdigest()
    name = f"{prefix}-{checksum}.sqlite.gz"
    path.rename(folder / name)
    return name, checksum


def _finish(path, folder, snapshot, coverage):
    """Use exactly the reader's update path, then seal the resulting base for new readers."""
    if not snapshot.records or any(row["kind"] != "Variable" for row in snapshot.records):
        raise ValueError("supply at least one batch of feature values")
    with RecordStore(path) as store:
        store.start_own_layer()
        own, base = store.layers()
        if base.name != "base" or not own.writable or store._db.execute("SELECT 1 FROM features").fetchone():
            raise ValueError("start with a sealed filings base")
        anchor = snapshot.records[-1]["id"]
        change = path.with_name("change.sqlite")
        _seal(snapshot, "base", base.version, change)
        file, checksum = _pack(change, folder, "changes/base")
        apply_changes(store, change, follows=base.version, anchor=anchor)
        change.unlink()
        db = store._db
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM layers WHERE writable")
            key, = db.execute("SELECT layer_key FROM layers").fetchone()
            content = digest(db, key)
            db.execute("UPDATE layers SET content_sha256 = ?", (content,))
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    refresh = {"version": base.version, "file": file, "sha256": checksum, "anchor": anchor}
    if base.catalog:
        refresh["catalog"], refresh["catalog_sha256"] = _pack(path, folder, "catalog")
    else:
        path.rename(folder / "base.sqlite")
    manifest = {"layer": "base", "version": base.version, "content_sha256": content,
                "input_sha256": base.content_sha256, "refresh": refresh, "coverage": coverage,
                "records_added": len(snapshot.records), "links_added": len(snapshot.links),
                "references": len(snapshot.dependencies),
                "attribution": "Stated feature values and accounts, selected and converted to base records. "
                               "CC BY 4.0 https://creativecommons.org/licenses/by/4.0/ "
                               "Quoted filing excerpts link to the original documents."}
    (folder / "release.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (folder / "BUILD.md").write_text(_instructions(manifest), encoding="utf-8")
    return manifest


def build(base, destination, batches, *, skyworks=False, exclude=()):
    """Build from a sealed input only. Never copy a personal workspace into a release."""
    destination = Path(destination)
    if destination.exists():
        raise ValueError(f"{destination} already exists")
    with TemporaryDirectory(dir=destination.parent) as temporary:
        work = Path(temporary)
        path = work / "base.sqlite"
        folder = work / "release"
        (folder / "changes").mkdir(parents=True)
        source, layer = _open_published(base)
        with closing(source):
            source.execute("BEGIN")
            if (layer["name"] != "base" or source.execute("SELECT count(*) FROM layers").fetchone()[0] != 1
                    or source.execute("SELECT 1 FROM features").fetchone()):
                raise ValueError("start with a sealed filings base")
            with closing(sqlite3.connect(path)) as target:
                source.backup(target)
            with RecordStore(path) as store:
                store.start_own_layer()
                coverage = list(_load(store, batches, skyworks, exclude))
                key, = store._db.execute("SELECT layer_key FROM layers WHERE writable").fetchone()
                snapshot = _snapshot(store._db, key, exporting=True, base_layer="base")
            path.unlink()
            with closing(sqlite3.connect(path)) as target:
                source.backup(target)
        manifest = _finish(path, folder, snapshot, coverage)
        folder.rename(destination)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("batches", nargs="+", metavar="DIRECTORY[:CIK]")
    parser.add_argument("--skyworks", action="store_true", help="append the curated customer and acquisition readings")
    parser.add_argument("--exclude", action="append", default=[], metavar="FEATURE:CIK",
                        help="omit one complete issuer history from a bulk batch and record the omission")
    args = parser.parse_args()
    batches = []
    for batch in args.batches:
        directory, separator, cik = batch.rpartition(":")
        batches.append((directory, cik) if separator else (batch, None))
    print(json.dumps(build(args.base, args.destination, batches, skyworks=args.skyworks, exclude=args.exclude), indent=2))


if __name__ == "__main__":
    main()
