"""Bring an attached layer up to date from the address where its publisher lists its versions.

The publisher keeps a file, versions.json, beside the layer's files:

    {"layer": "base", "versions": [
        {"version": "2026.11.24", "file": "base-2026.11.24.sqlite.zst"},
        {"version": "2026.11.25", "follows": "2026.11.24", "file": "changes/base-2026.11.25.sqlite.gz", "sha256": "..."}]}

An entry with `follows` is a change file (layers.apply_changes): what is new since that version, gzipped, with
the hash of the file as served. An entry without is a whole layer, the way a new workspace starts. From the
version a workspace holds, the change files are followed one to the next and applied in turn.
A base entry may carry a refresh for that same filing day. Its catalog already includes the new
readings. Older copies apply the addition once, including when they hold a later filing day.
"""

from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
from importlib.resources import files
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
import zlib

from ..utils._version import USER_AGENT
from .layers import LayerAttachment, apply_changes

BASE = "https://data.statedlabs.com/base/"  # Where the base layer's versions are listed.
_AGENT = {"User-Agent": USER_AGENT}


@dataclass(frozen=True)
class LayerPull:
    layer: str
    was: str  # The version held before.
    version: str  # The version held now: the same when there was nothing newer.
    applied: list[LayerAttachment]  # One for each change file, in the order applied.


def pull(store, address: str = BASE, *, open_url=urlopen) -> LayerPull:
    address, name, entries = _listing(address, open_url)
    held = next((layer for layer in store.layers() if layer.name == name and not layer.writable), None)
    if held is None:
        raise ValueError(f"{address} lists versions of the layer {name!r}, which this workspace does not hold")
    if not any(entry["version"] == held.version for entry in entries):
        raise ValueError(f"{address} does not list version {held.version} of {name}, so nothing there follows it")
    return _advance(store, address, name, _chain(address, entries), held.version, open_url)


def _listing(address, open_url):
    if os.environ.get("STATED_FETCH", "").strip() == "0":
        raise ValueError("fetching from the web is off in this session: it reads only what the graph holds (STATED_FETCH=0)")
    if not isinstance(address, str) or not address.startswith(("http://", "https://")):
        raise ValueError("the address must be an http or https address")
    address = address.rstrip("/") + "/"
    try:
        with open_url(Request(address + "versions.json", headers=_AGENT), timeout=60) as response:
            listing = json.loads(response.read(5_000_000))
        name, entries = listing["layer"], listing["versions"]
        if not isinstance(entries, list) or not entries or not isinstance(name, str) or not name.strip():
            raise ValueError
        # The original filing publisher still serves the same daily chain to
        # older clients. Pin the first combined catalog to that exact chain.
        if address == BASE and name == "base":
            release = json.loads((files("stated.catalog") / "base.json").read_bytes())
            for entry in entries:
                if entry["version"] == release["version"] and entry.get("sha256") == release["filing_sha256"]:
                    entry.setdefault("refresh", release["refresh"])
                for addition in release.get("additions", ()):
                    if entry["version"] == addition["version"] and entry.get("sha256") == addition["filing_sha256"]:
                        additions = entry.setdefault("additions", [])
                        if not isinstance(additions, list):
                            raise ValueError
                        additions.append(addition)
        for entry in entries:
            if "additions" in entry and not isinstance(entry["additions"], list):
                raise ValueError
            for update in _updates(entry):
                required = ("file", "sha256", "anchor")
                if "catalog" in update:
                    required += ("catalog", "catalog_sha256")
                if (name != "base" or update["version"] != entry["version"]
                        or not all(isinstance(update[field], str) and update[field].strip() for field in required)):
                    raise ValueError
            fields = ("version", "file", "follows", "sha256") if "follows" in entry else ("version",)
            if not all(isinstance(entry[field], str) and entry[field].strip() for field in fields):
                raise ValueError
        return address, name, entries
    except (URLError, OSError, HTTPException) as error:
        raise _unfetched(address + "versions.json", error) from None
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"{address}versions.json is not a list of a layer's versions") from None


def _updates(entry):
    if "refresh" in entry:
        yield entry["refresh"]
    yield from entry.get("additions", ())


def _chain(address, entries):
    error = f"{address}versions.json must list one chain of unique versions from a single whole layer"
    steps = {entry.get("follows"): entry for entry in entries}
    if len(steps) != len(entries) or len({entry["version"] for entry in entries}) != len(entries):
        raise ValueError(error)
    ordered = []
    predecessor = None
    while predecessor in steps:
        entry = steps.pop(predecessor)
        ordered.append(entry)
        predecessor = entry["version"]
    if steps:
        raise ValueError(error)
    return ordered


def _advance(store, address, name, chain, version, open_url):
    previous, applied = version, []
    start = next(index for index, entry in enumerate(chain) if entry["version"] == version)
    with TemporaryDirectory() as work:
        path = Path(work) / "change.sqlite"
        for index, entry in enumerate(chain):
            if index > start:
                _fetch_layer(address, name, entry, path, open_url)
                applied.append(store.apply_layer_changes(path, follows=version))
                path.unlink()
                version = entry["version"]
            # A client may already have this filing day or a later one. The
            # anchor was committed atomically with every other row in the update.
            for update in _updates(entry):
                if store._db.execute(
                        """SELECT 1 FROM records JOIN layers USING (layer_key)
                           WHERE id = ? AND name = ? AND NOT writable AND kind = 'Variable'""",
                        (update["anchor"], name)).fetchone():
                    continue
                _fetch_layer(address, name, update, path, open_url)
                applied.append(apply_changes(store, path, follows=version, anchor=update["anchor"]))
                path.unlink()
    return LayerPull(name, previous, version, applied)


def _fetch_layer(address, name, entry, path, open_url, *, catalog=False):
    from .layers import _open_published

    file = entry.get("catalog" if catalog else "file")
    if not isinstance(file, str) or not file:
        raise ValueError(f"{address}versions.json lists no catalog to start from")
    url = urljoin(address, file)
    if not url.startswith(address):
        raise ValueError(f"{address}versions.json names a file outside its own address: {file}")
    _download(url, entry.get("catalog_sha256") if catalog else entry["sha256"], path, open_url)
    published, manifest = _open_published(path)
    try:
        if catalog and "anchor" in entry and not published.execute(
                "SELECT 1 FROM records WHERE layer_key = ? AND id = ? AND kind = 'Variable'",
                (manifest["layer_key"], entry["anchor"])).fetchone():
            raise ValueError(f"{url} lacks the listed base reading {entry['anchor']}")
    finally:
        published.close()
    if manifest["name"] != name or manifest["version"] != entry["version"]:
        raise ValueError(f"{url} holds {manifest['name']} version {manifest['version']}, expected {name} version {entry['version']}")
    if catalog and not manifest["catalog"]:
        raise ValueError(f"{url} is not a catalog")


def _unfetched(url: str, error: Exception) -> ValueError:
    if isinstance(error, HTTPError):
        error.close()
    return ValueError(f"could not fetch {url}: {error}")


def start_from_catalog(path: str | Path, address: str = BASE, *, layer: str = "workspace", open_url=urlopen) -> LayerPull:
    """Install a catalog and all listed updates before making the new database visible."""
    from ..storage.store import RecordStore

    path = Path(path)
    if path.exists():
        raise ValueError(f"{path} already exists; a catalog starts a new database")
    address, name, entries = _listing(address, open_url)
    chain = _chain(address, entries)
    with TemporaryDirectory(dir=path.parent) as work:
        part = Path(work) / "catalog.sqlite"
        latest = next((item["refresh"] for item in reversed(chain) if "catalog" in item.get("refresh", {})), chain[0])
        _fetch_layer(address, name, latest, part, open_url, catalog=True)
        with RecordStore(part) as store:
            store.start_own_layer(layer)
            result = _advance(store, address, name, chain, latest["version"], open_url)
        os.link(part, path)
    return result


def _download(url: str, digest: str | None, path: Path, open_url) -> None:
    """Save a file, unpacked if gzipped, having checked the bytes served against the hash listed, if one is."""
    found, unpack = sha256(), zlib.decompressobj(wbits=31) if url.endswith(".gz") else None
    try:
        with open_url(Request(url, headers=_AGENT), timeout=60) as response, path.open("wb") as file:
            while block := response.read(1 << 20):
                found.update(block)
                file.write(unpack.decompress(block) if unpack else block)
            if unpack:
                file.write(unpack.flush())
                if not unpack.eof or unpack.unused_data:
                    raise ValueError(f"{url} contains an incomplete gzip stream or unexpected trailing data")
    except (URLError, OSError, HTTPException, zlib.error) as error:
        raise _unfetched(url, error) from None
    if digest is not None and found.hexdigest() != digest:
        raise ValueError(f"{url} does not match the hash its list gives; nothing of it was applied")
