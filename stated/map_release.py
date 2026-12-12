"""Build a local release from independent published issuer histories over a clean base."""

import argparse
from contextlib import closing
from dataclasses import replace
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from . import demo
from .layers import _seal, _snapshot
from .store import RecordStore


def _addition(snapshot, previous):
    """Each batch adds complete series. Its own links only reach this batch or the base."""
    records = [row for row in snapshot.records if row["id"] not in previous]
    identities = {row["id"] for row in records}
    links = [row for row in snapshot.links if row["from_id"] in identities]
    targets = {row["to_id"] for row in links} - identities
    if not records or targets & previous:
        raise ValueError("each batch must supply separate, complete issuer histories")
    definitions = set()
    for row in records:
        attrs = json.loads(row["attributes"])
        definitions.add(attrs.get("feature") or attrs["set"])
        targets.update(item["source_id"] for item in attrs["citations"])
    return replace(snapshot, records=records, links=links,
                   definitions=[row for row in snapshot.definitions if row["id"] in definitions],
                   dependencies=[row for row in snapshot.dependencies if row[1] in targets])


def _file(folder, path, exported):
    with path.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    return {"version": exported.version, "file": path.relative_to(folder).as_posix(),
            "sha256": digest, "bytes": path.stat().st_size, "content_sha256": exported.content_sha256,
            "records": exported.records, "links": exported.links}


def _instructions(manifest):
    batches = []
    for entry in manifest["versions"]:
        coverage = entry["coverage"]
        if coverage.get("curated"):
            batches.append("--skyworks")
            continue
        selection = ":" + coverage["cik"] if coverage["cik"] else ""
        batches.append(coverage["feature"] + selection)
    return f"""# Local map candidate

{manifest["attribution"]}

The build used base version {manifest['base']['version']}. See versions.json for input URLs,
coverage, byte counts and SHA-256 hashes. Keep the matching releases locally under their
feature names, including release.json, definition.json, members.json and the selected
companies/<CIK>.json files or values.parquet for a whole family.
If --skyworks is present, use the matching bundled stated/skyworks.json.
Its customer and deal readings are curated examples for one company.

Rebuild with a clean copy of the corresponding base and a new output directory.
Database write times and file hashes can differ between builds.

    python -m stated.map_release base.sqlite rebuilt {' '.join(batches)}

To read, update the base first. Verify map.sqlite against latest.sha256 in versions.json.
The map holds cited excerpts. Reading the full text requires the base or its service.

    stated --db research.sqlite attach-layer map.sqlite
    stated --db research.sqlite layers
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


def _load(store, batches, skyworks):
    for directory, cik in batches:
        counts = store.import_release(directory, cik=cik)
        if counts["unchanged"] or not counts["added"]:
            raise ValueError("a release batch is empty or overlaps an earlier batch")
        yield counts | {"cik": cik, "source": f"https://data.statedlabs.com/features/{counts['feature']}/"}
    if skyworks:
        yield _skyworks(store)


def _assemble(store, folder, batches, skyworks):
    own, base = store.layers()
    key = store._db.execute("SELECT layer_key FROM layers WHERE writable").fetchone()[0]
    versions, previous = [], set()
    (folder / "changes").mkdir()
    for number, coverage in enumerate(_load(store, batches, skyworks), start=1):
        snapshot = _snapshot(store._db, key, exporting=True, base_layer=base.name)
        version = snapshot.digest()
        if not versions:
            path = folder / "map-1.sqlite"
            exported = _seal(snapshot, own.name, version, path)
            entry = _file(folder, path, exported)
        else:
            change = folder / "changes" / f"map-{number}.sqlite"
            exported = _seal(_addition(snapshot, previous), own.name, version, change)
            path = change.with_suffix(".sqlite.gz")
            with change.open("rb") as source, gzip.open(path, "wb") as packed:
                shutil.copyfileobj(source, packed)
            change.unlink()
            entry = _file(folder, path, exported) | {"follows": versions[-1]["version"]}
        entry["coverage"] = coverage
        versions.append(entry)
        previous = {row["id"] for row in snapshot.records}
    if not versions:
        raise ValueError("supply at least one batch")
    latest = folder / "map.sqlite"
    full = store.export_layer(latest, version=version, base_layer=base.name)
    manifest = {"layer": own.name, "versions": versions, "latest": _file(folder, latest, full),
                "base": {"name": base.name, "version": base.version, "content_sha256": base.content_sha256,
                         "references": len(snapshot.dependencies)},
                "attribution": "Stated feature values and accounts, selected and converted to Stated layers. "
                               "CC BY 4.0 https://creativecommons.org/licenses/by/4.0/ "
                               "Quoted filing excerpts link to the original documents."}
    (folder / "versions.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (folder / "BUILD.md").write_text(_instructions(manifest), encoding="utf-8")
    return manifest


def build(base, destination, batches, *, skyworks=False):
    """Stage privately. Never modify the input or publish an incomplete directory."""
    destination = Path(destination)
    if destination.exists():
        raise ValueError(f"{destination} already exists")
    with TemporaryDirectory(dir=destination.parent) as temporary:
        work = Path(temporary)
        builder = work / "builder.sqlite"
        with RecordStore(base, read_only=True) as source, closing(sqlite3.connect(builder)) as target:
            source._db.backup(target)
        folder = work / "release"
        folder.mkdir()
        with RecordStore(builder) as store:
            store.start_own_layer("map")
            layers = store.layers()
            if (len(layers) != 2 or layers[0].name != "map" or layers[1].name != "base"
                    or store._db.execute("SELECT 1 FROM records JOIN layers USING (layer_key) WHERE writable LIMIT 1").fetchone()
                    or store._db.execute("SELECT 1 FROM features LIMIT 1").fetchone()):
                raise ValueError("start with a sealed base or a clean catalog with an empty map layer")
            manifest = _assemble(store, folder, batches, skyworks)
        folder.rename(destination)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("batches", nargs="+", metavar="DIRECTORY[:CIK]")
    parser.add_argument("--skyworks", action="store_true", help="append the curated customer and acquisition readings")
    args = parser.parse_args()
    batches = []
    for batch in args.batches:
        directory, separator, cik = batch.rpartition(":")
        batches.append((directory, cik) if separator else (batch, None))
    print(json.dumps(build(args.base, args.destination, batches, skyworks=args.skyworks), indent=2))


if __name__ == "__main__":
    main()
