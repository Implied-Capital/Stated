"""An index over every passage embedding in a database, for a search that names no company and no document.

A search inside one company compares that company's embeddings one by one. A database of millions cannot be
searched that way, so it gets an index, built the way minDB builds one: a small compressed Faiss index gives a
shortlist of passages, and the store then compares the shortlist's stored embeddings exactly. Embeddings are
reduced with PCA, grouped into clusters (IVF) and compressed with product quantisation to 32 bytes a passage;
the number of clusters and how many of them a search reads follow minDB's rules.

The index is derived and lives in a folder beside the database, `<name>.vectors`. It also keeps the day each
passage's Source is first seen, so that a search at a cutoff looks only among passages a reader on that date
could see; the store checks every passage it returns against the cutoff again. Passages added after the index
was built are compared exactly alongside its shortlist, and `index_vectors` adds them to it. It trains again
once fewer than half the embeddings were there when it was last trained.

A published layer may come with its index already built, named in the layer's list of versions: `fetch_index`
downloads it, which saves building one over millions of passages. It fits any database started from that
layer's first file, whose passages are numbered as the index numbers them.

Building and reading the index need Faiss and NumPy: `pip install "stated-ai[index]"`.
"""

from contextlib import redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import shutil
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from ..catalog.pull import _AGENT, BASE, _unfetched
from ..storage.store import EXACT_VECTORS, RecordStore

SHORTLIST = 500  # Passages the compressed index hands back for exact comparison: minDB's default.
PCA, BYTES = 256, 32  # minDB's defaults for embeddings of 300 to 1,000 numbers.
TRAINING_PER_CLUSTER = 50  # Faiss asks for at least 39 embeddings a cluster to train on.
LARGE = 4096  # From this many clusters, train them in two levels: first groups of clusters, then the clusters in each.
RETRAIN_AT = 0.5  # Train again once this share or less of the embeddings were there at the last training.
NEVER = 65_535  # The day of a passage no cutoff sees: its Source has no publication date.
_EPOCH = date(1970, 1, 1).toordinal()
_open: dict[Path, tuple[int, "VectorIndex"]] = {}


def _libraries():
    try:
        import faiss
        import numpy
    except ImportError:
        raise ValueError('the vector index needs Faiss and NumPy: pip install "stated-ai[index]"') from None
    return faiss, numpy


def index_folder(db_path: str | Path) -> Path:
    path = Path(db_path).resolve()
    return path.with_name(path.stem + ".vectors")


def _day(day: str | None) -> int:
    return NEVER if day is None else max(0, min(NEVER - 1, date.fromisoformat(day[:10]).toordinal() - _EPOCH))


class VectorIndex:
    """An index as built, opened for searching. `through` is the last passage it covers."""

    def __init__(self, folder: Path):
        faiss, np = _libraries()
        self.about = json.loads((folder / "about.json").read_text(encoding="utf-8"))
        self.through, self.model = self.about["through"], self.about["model"]
        self._index = faiss.read_index(str(folder / "index.faiss"), faiss.IO_FLAG_MMAP | faiss.IO_FLAG_READ_ONLY)
        self._days = np.load(folder / "days.npy", mmap_mode="r")
        if self._index.ntotal != self.about["indexed"] or len(self._days) != self.through + 1:
            raise ValueError(f"the vector index in {folder} is incomplete: build it again with stated index-vectors --rebuild")

    def nearest(self, vector: bytes, *, as_of: str | None = None, limit: int = SHORTLIST) -> list[int]:
        """The keys of the passages the index finds nearest a stored-form embedding, among those first seen
        by `as_of`. It is a shortlist: compare the stored embeddings to rank it."""
        faiss, np = _libraries()
        reads = faiss.SearchParametersIVF(nprobe=self.about["nprobe"])
        if as_of is not None:
            seen = np.packbits(self._days <= _day(as_of), bitorder="little")
            reads.sel = selector = faiss.IDSelectorBitmap(seen.size, faiss.swig_ptr(seen))  # Kept until the search returns.
        question = np.frombuffer(vector, dtype=np.int8).astype(np.float32)[None]
        _, found = self._index.search(question, limit, params=faiss.SearchParametersPreTransform(index_params=reads))
        return [int(key) for key in found[0] if key >= 0]


def open_index(db_path: str | Path | None) -> VectorIndex | None:
    """The database's index, or None when none was built. It is kept open and read again when it changes."""
    if db_path is None:
        return None
    folder = index_folder(db_path)
    try:
        changed = (folder / "about.json").stat().st_mtime_ns
    except OSError:
        return None
    if folder not in _open or _open[folder][0] != changed:
        try:
            _open[folder] = (changed, VectorIndex(folder))
        except ValueError:
            if folder not in _open:  # Caught while it was being replaced: the one already open still serves.
                raise
    return _open[folder][1]


def _batches(db, np, after: int, size: int = 50_000):
    """Stored embeddings numbered after `after`, in order: their keys, their Sources' keys and the numbers."""
    while rows := db.execute(
            """SELECT v.passage_key, p.source_key, v.vector FROM passage_vectors v
               JOIN passages p ON p.passage_key = v.passage_key WHERE v.passage_key > ?
               ORDER BY v.passage_key LIMIT ?""", (after, size)).fetchall():
        after = rows[-1][0]
        yield (np.array([row[0] for row in rows], dtype=np.int64), [row[1] for row in rows],
               np.frombuffer(b"".join(row[2] for row in rows), dtype=np.int8).reshape(len(rows), -1).astype(np.float32))


def _train(db, faiss, np, count: int, through: int, dimensions: int, train_vectors: int | None):
    """A trained, empty index for `count` embeddings, and how many clusters a search of it reads."""
    clusters = max(1, int(0.2 * count ** 0.75))
    sample = min(count, train_vectors or TRAINING_PER_CLUSTER * clusters)
    keys = np.sort(np.random.default_rng(0).choice(through, min(through, int(sample * through / count)), replace=False)) + 1
    stored, held = np.empty((len(keys), dimensions), dtype=np.int8), 0  # Filled in place: the sample is the most memory a build takes.
    for start in range(0, len(keys), 10_000):
        rows = b"".join(row[0] for row in db.execute(
            "SELECT vector FROM passage_vectors WHERE passage_key IN (SELECT value FROM json_each(?))",
            (json.dumps(keys[start:start + 10_000].tolist()),)))
        stored[held:held + len(rows) // dimensions] = np.frombuffer(rows, dtype=np.int8).reshape(-1, dimensions)
        held += len(rows) // dimensions
    stored = stored[:held]
    reduce = faiss.PCAMatrix(dimensions, min(PCA, dimensions))
    reduce.train(stored[::max(1, held // 200_000)].astype(np.float32))  # Spread over the sample, which is in the order written.
    reduced = np.empty((held, reduce.d_out), dtype=np.float32)
    for start in range(0, held, 100_000):
        reduced[start:start + 100_000] = reduce.apply(stored[start:start + 100_000].astype(np.float32))
    del stored
    size = next(n for n in (BYTES, 16, 8, 4, 2, 1) if reduced.shape[1] % n == 0)
    grouped = faiss.index_factory(reduced.shape[1], f"IVF{clusters},PQ{size}")
    grouped.do_polysemous_training = False  # The factory turns it on; nothing here reads what it makes.
    if clusters >= LARGE:
        with redirect_stdout(io.StringIO()):  # Faiss's helper prints as it goes.
            from faiss.contrib.clustering import train_ivf_index_with_2level
            train_ivf_index_with_2level(grouped, reduced)
    else:
        grouped.train(reduced)
    nprobe = float(np.interp(np.log(clusters), np.log([200, 1000, 6350, 200_000]), [0.5, 0.25, 0.07, 0.03])) * clusters
    index = faiss.IndexPreTransform(reduce, grouped)
    index.own_fields = False  # Python holds both parts while the index is filled and written.
    return index, (reduce, grouped), clusters, max(1, int(nprobe))


def index_vectors(db_path: str | Path, *, rebuild: bool = False, train_vectors: int | None = None, say=None) -> dict:
    """Build the database's index, or add to it the passages embedded since. Returns what the index holds.
    `say`, if given, is called with a line as the work goes on: a build over millions takes hours.

    A database of no more than EXACT_VECTORS embeddings needs none: a search compares them all. The index is
    trained on a sample (`train_vectors` of them, by default 50 a cluster) when there is none, when `rebuild`
    is set, or when half or more of the embeddings arrived after the last training. Adding takes the passages
    numbered after the last one indexed, so a document split long ago and embedded only now needs `rebuild`.
    """
    faiss, np = _libraries()
    folder = index_folder(db_path)
    with RecordStore(db_path, read_only=True) as store:
        db = store._db
        old = None if rebuild or not (folder / "about.json").is_file() else json.loads((folder / "about.json").read_text(encoding="utf-8"))
        through = db.execute("SELECT coalesce(max(passage_key), 0) FROM passage_vectors").fetchone()[0]
        space = db.execute("SELECT model, dimensions FROM vector_space").fetchone()
        if old is not None and old["through"] == through and space is not None and old["model"] == space["model"]:
            # Nothing was embedded since: the files stay as they are, and the embeddings are not even counted,
            # which over millions takes minutes.
            return old | {"embeddings": old["indexed"], "needed": True, "folder": str(folder)}
        count = db.execute("SELECT count(*) FROM passage_vectors").fetchone()[0]
        if count <= EXACT_VECTORS:
            return {"indexed": 0, "embeddings": count, "needed": False}
        if old is not None and (old["model"] != space["model"] or old["trained_on"] <= RETRAIN_AT * count):
            old = None
        if old is None:
            index, parts, clusters, nprobe = _train(db, faiss, np, count, through, space["dimensions"], train_vectors)
            days, after, trained_on = np.full(through + 1, NEVER, dtype=np.uint16), 0, count
            if say is not None:
                say(f"trained {clusters:,} clusters for {count:,} embeddings")
        else:
            index = faiss.read_index(str(folder / "index.faiss"))
            days = np.full(through + 1, NEVER, dtype=np.uint16)
            earlier = np.load(folder / "days.npy")
            days[:len(earlier)] = earlier[:through + 1]
            clusters, nprobe, after, trained_on = old["clusters"], old["nprobe"], old["through"], old["trained_on"]
        seen = {}  # When each Source is first seen, by the store's own rule.
        for keys, sources, vectors in _batches(db, np, after):
            for source in set(sources) - seen.keys():
                seen[source] = _day(db.execute("SELECT visible_from FROM record_visibility WHERE record_key = ?", (source,)).fetchone()[0])
            index.add_with_ids(vectors, keys)
            days[keys] = [seen[source] for source in sources]
            if say is not None and index.ntotal % 1_000_000 < len(keys):
                say(f"{index.ntotal:,} of {count:,} embeddings indexed")
    about = {"model": space["model"], "dimensions": space["dimensions"], "indexed": index.ntotal, "through": through,
             "trained_on": trained_on, "clusters": clusters, "nprobe": nprobe}
    folder.mkdir(exist_ok=True)
    faiss.write_index(index, str(folder / "index.faiss.new"))
    with open(folder / "days.npy.new", "wb") as file:
        np.save(file, days)
    (folder / "about.json.new").write_text(json.dumps(about), encoding="utf-8")
    for name in ("index.faiss", "days.npy", "about.json"):  # The description last: readers open by it.
        os.replace(folder / (name + ".new"), folder / name)
    return about | {"embeddings": count, "needed": True, "folder": str(folder)}


def fetch_index(db_path: str | Path, address: str = BASE, *, open_url=urlopen, say=None) -> dict:
    """Download the index published for the layer whose versions are listed at an address, put it beside the
    database, and add to it the passages embedded since. Returns what `index_vectors` does.

    The list's first entry names the index's folder as `vectors`. The index numbers passages as the layer's
    first file does, so the database must have started from that file: it is refused when this database does
    not hold as many passages under those numbers, or when the index does not find a sample of them by their own
    embeddings."""
    if os.environ.get("STATED_FETCH", "").strip() == "0":
        raise ValueError("fetching from the web is off in this session: it reads only what the graph holds (STATED_FETCH=0)")
    faiss, np = _libraries()
    address = address.rstrip("/") + "/"
    try:
        with open_url(Request(address + "versions.json", headers=_AGENT), timeout=60) as response:
            listing = json.loads(response.read(5_000_000))
        name, listed = listing["layer"], {entry["version"] for entry in listing["versions"]}
        named = next((entry.get("vectors") for entry in listing["versions"] if "follows" not in entry), None)
    except (URLError, TimeoutError) as error:
        raise _unfetched(address + "versions.json", error) from None
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"{address}versions.json is not a list of a layer's versions") from None
    if not isinstance(named, str) or not named:
        raise ValueError(f"{address}versions.json names no index for {name}: build one with stated index-vectors")
    source = urljoin(address, named.rstrip("/") + "/")
    if not source.startswith(address):
        raise ValueError(f"{address}versions.json names a folder outside its own address: {named}")
    with RecordStore(db_path, read_only=True) as store:
        if not any(layer.name == name and not layer.writable and layer.version in listed for layer in store.layers()):
            raise ValueError(f"this database holds no version of {name} that {address} lists, so its index does not fit")
        folder = index_folder(db_path)
        part = folder.with_name(folder.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir()
        try:
            for file in ("about.json", "days.npy", "index.faiss"):
                try:
                    with open_url(Request(source + file, headers=_AGENT), timeout=60) as response, open(part / file, "wb") as out:
                        shutil.copyfileobj(response, out, 1 << 20)
                except (URLError, TimeoutError) as error:
                    raise _unfetched(source + file, error) from None
                if say is not None:
                    say(f"fetched {file}, {(part / file).stat().st_size:,} bytes")
            try:
                fetched = VectorIndex(part)  # Opening it checks that the three files agree.
            except (ValueError, KeyError, RuntimeError, OSError):
                raise ValueError(f"{source} does not hold a whole index") from None
            about = fetched.about
            held = store._db.execute("SELECT count(*) FROM passage_vectors WHERE passage_key <= ?", (about["through"],)).fetchone()[0]
            sample = [store._db.execute("SELECT passage_key, vector FROM passage_vectors WHERE passage_key BETWEEN ? AND ? LIMIT 1",
                                        (1 + n * about["through"] // 20, about["through"])).fetchone() for n in range(20)]
            found = sum(row is not None and row[0] in fetched.nearest(row[1], limit=10) for row in sample)
            del fetched
            if held != about["indexed"] or store.vector_model() != about["model"] or found < 10:
                raise ValueError(f"the index at {source} covers {about['indexed']:,} passages numbered up to {about['through']:,}; "
                                 f"this database holds {held:,} there, so it did not start from that layer's first file")
            folder.mkdir(exist_ok=True)
            for file in ("index.faiss", "days.npy", "about.json"):  # The description last: readers open by it.
                os.replace(part / file, folder / file)
        finally:
            shutil.rmtree(part, ignore_errors=True)
    return index_vectors(db_path, say=say)
