from contextlib import contextmanager, redirect_stderr, redirect_stdout
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from stated import Embedder, LayerWriter, RecordStore
from stated.cli import main
from stated.retrieval import candidates
from stated.vector_index import fetch_index, index_folder, index_vectors, open_index

try:
    import faiss  # noqa: F401
    import numpy as np
except ImportError:
    np = None

PER_DOCUMENT, YEARS = 2200, (2020, 2021, 2022, 2023, 2024)


@contextmanager
def quiet():
    """Faiss warns on the process's own stderr about training sets as small as a test's."""
    kept = os.dup(2)
    with open(os.devnull, "w") as nowhere:
        os.dup2(nowhere.fileno(), 2)
        try:
            yield
        finally:
            os.dup2(kept, 2)
            os.close(kept)


class Stored(Embedder):
    """A stand-in model whose embedding of a question is the stored embedding the test names."""
    model = "stored"

    def __init__(self, vector: bytes):
        self.vector = vector

    def embed(self, texts):
        return (self.vector,)

    def _embed(self, texts):
        raise AssertionError("not used")


@unittest.skipIf(np is None, "the vector index needs Faiss and NumPy")
class VectorIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Five documents of 2,200 passages, one published each year, with embeddings that lie in loose groups."""
        cls.enterClassContext(patch("stated.store.EXACT_VECTORS", 100))
        cls.enterClassContext(patch("stated.retrieval.EXACT_VECTORS", 100))
        cls.enterClassContext(patch("stated.vector_index.EXACT_VECTORS", 100))
        cls.path = Path(cls.enterClassContext(TemporaryDirectory())) / "research.sqlite"
        rng = np.random.default_rng(1)
        centers = rng.standard_normal((40, 512))
        cls.vectors, cls.sources = {}, []
        with RecordStore(cls.path) as db:
            for year in YEARS:
                cls.sources.append(cls.add(db, f"report {year}", f"{year}-03-01", centers, rng))
        cls.about = index_vectors(cls.path)

    @classmethod
    def add(cls, db, name, published, centers, rng, count=PER_DOCUMENT):
        parts = [f"{name} passage {n}\n" for n in range(count)]
        source = db.ingest_source(description=name, document_text="".join(parts), author_id="loader", attributes={"published": published})
        ends = np.cumsum([len(part) for part in parts])
        db.set_passages(source.id, list(zip([0, *ends[:-1].tolist()], ends.tolist())))
        numbers = centers[rng.integers(0, len(centers), count)] + 0.7 * rng.standard_normal((count, 512))
        numbers /= np.linalg.norm(numbers, axis=1, keepdims=True)
        stored = [row.tobytes() for row in np.clip(np.rint(numbers * 400), -127, 127).astype(np.int8)]
        db.set_passage_vectors(source.id, stored, model="stored")
        cls.vectors.update({part: vector for part, vector in zip(parts, stored)})
        return source.id

    def test_the_index_covers_every_embedding_and_is_kept_beside_the_database(self):
        self.assertEqual({key: self.about[key] for key in ("indexed", "embeddings", "trained_on", "needed", "model")},
                         {"indexed": 11000, "embeddings": 11000, "trained_on": 11000, "needed": True, "model": "stored"})
        self.assertEqual(self.about["clusters"], int(0.2 * 11000 ** 0.75))
        self.assertEqual(sorted(p.name for p in index_folder(self.path).iterdir()), ["about.json", "days.npy", "index.faiss"])
        self.assertEqual(index_vectors(self.path)["indexed"], 11000)  # Nothing new: nothing is added twice.

    def test_a_search_of_everything_finds_the_nearest_passages_through_the_index(self):
        for name in ("report 2020 passage 7\n", "report 2022 passage 1500\n", "report 2024 passage 2199\n"):
            with self.subTest(name), RecordStore(self.path, read_only=True) as db:
                found, how = candidates(db, "a question", embedder=Stored(self.vectors[name]), limit=5)
                self.assertEqual((found[0].text, how, len(found)), (name, "embedding", 5))
                # The five are the five nearest of all 11,000, compared exactly.
                query = np.frombuffer(self.vectors[name], dtype=np.int8).astype(np.int64)
                scores = {text: int(query @ np.frombuffer(vector, dtype=np.int8).astype(np.int64)) for text, vector in self.vectors.items()}
                self.assertEqual([s.text for s in found], sorted(scores, key=lambda text: -scores[text])[:5])

    def test_a_search_at_a_cutoff_looks_only_among_what_was_published_by_then(self):
        index, later = open_index(self.path), self.vectors["report 2024 passage 2199\n"]
        with RecordStore(self.path, as_of="2022-12-31", read_only=True) as then:
            shortlist = index.nearest(later, as_of="2022-12-31")
            self.assertEqual(len(shortlist), 500)  # A full shortlist, all of it visible.
            kept = then.nearest_passages(later, shortlist=shortlist, after=index.through, limit=500)
            self.assertEqual(len(kept), 500)
            found, how = candidates(then, "a question", embedder=Stored(later), limit=20)
        self.assertEqual((how, {s.text[:11] for s in found} <= {"report 2020", "report 2021", "report 2022"}), ("embedding", True))
        self.assertEqual(index.nearest(later, as_of="2019-12-31"), [])

    def test_passages_embedded_after_the_index_was_built_are_found_and_then_added(self):
        with TemporaryDirectory() as directory, quiet():
            path = Path(directory) / "research.sqlite"
            rng = np.random.default_rng(2)
            centers = rng.standard_normal((40, 512))
            with RecordStore(path) as db:
                self.add(db, "first", "2023-01-01", centers, rng, count=600)
            self.assertEqual(index_vectors(path)["indexed"], 600)
            with RecordStore(path) as db:
                self.add(db, "second", "2024-01-01", centers, rng, count=300)
                found, how = candidates(db, "a question", embedder=Stored(self.vectors["second passage 12\n"]), limit=3)
                self.assertEqual((found[0].text, how), ("second passage 12\n", "embedding"))
            added = index_vectors(path)
            self.assertEqual((added["indexed"], added["trained_on"], added["through"]), (900, 600, 900))
            written = (path.with_suffix(".vectors") / "index.faiss").stat().st_mtime_ns
            again = index_vectors(path)  # Nothing was embedded since: the files are left as they are.
            self.assertEqual((again["indexed"], again["through"], again["needed"]), (900, 900, True))
            self.assertEqual((path.with_suffix(".vectors") / "index.faiss").stat().st_mtime_ns, written)
            with RecordStore(path) as db:  # Half or more arrived since the training: it trains again.
                self.add(db, "third", "2024-06-01", centers, rng, count=400)
            self.assertEqual({key: index_vectors(path)[key] for key in ("indexed", "trained_on")}, {"indexed": 1300, "trained_on": 1300})
            # At a cutoff before the third document, the index hands back none of its passages (numbered from 901).
            earlier = open_index(path).nearest(self.vectors["third passage 5\n"], as_of="2024-03-01", limit=1300)
            self.assertTrue(earlier and max(earlier) <= 900)

    def test_a_small_database_needs_no_index_and_the_command_says_so(self):
        with TemporaryDirectory() as directory, patch("stated.vector_index.EXACT_VECTORS", 25_000):
            path = Path(directory) / "research.sqlite"
            with RecordStore(path) as db:
                self.add(db, "only", "2024-01-01", np.zeros((1, 512)) + 1, np.random.default_rng(3), count=40)
            out = StringIO()
            with redirect_stdout(out), redirect_stderr(StringIO()):
                self.assertEqual(main(["--db", str(path), "index-vectors"]), 0)
            self.assertEqual(json.loads(out.getvalue()), {"indexed": 0, "embeddings": 40, "needed": False})
            self.assertFalse(index_folder(path).exists())
            self.assertIsNone(open_index(path))
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as refused:
                self.assertEqual(main(["--db", str(path), "--read-only", "index-vectors"]), 1)
            self.assertIn("not available in a read-only session", refused.getvalue())


if __name__ == "__main__":
    unittest.main()


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(np is None, "the vector index needs Faiss and NumPy")
class FetchedIndexTests(unittest.TestCase):
    """A publisher builds the index over a layer's first file and lists it; a database started from that file
    downloads it instead of building one."""

    def setUp(self):
        for module in ("store", "retrieval", "vector_index"):
            self.enterContext(patch(f"stated.{module}.EXACT_VECTORS", 100))
        self.enterContext(patch.dict(os.environ, {"STATED_FETCH": ""}))
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.site = self.directory / "site"
        self.site.mkdir()
        self.rng = np.random.default_rng(2)
        published = self.write("base.sqlite", documents=3)
        with quiet():
            index_vectors(published)
        shutil.copytree(index_folder(published), self.site / "base-1.vectors")
        self.path = self.directory / "research.sqlite"
        shutil.copy(published, self.path)
        with RecordStore(self.path) as db:  # The user's own layer, with a document embedded after the index was built.
            db.start_own_layer("fund")
            self.own = db.ingest_source(description="A note", document_text="mine\n" * 50, author_id="loader", attributes={"published": "2024-05-01"})
            db.set_passages(self.own.id, [(5 * n, 5 * n + 5) for n in range(50)])
            db.set_passage_vectors(self.own.id, self.stored(50), model="stored")
        self.listing = {"layer": "base", "versions": [{"version": "1", "file": "base-1.sqlite.zst", "vectors": "base-1.vectors/"}]}
        self.list()
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(self.site)))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f"http://127.0.0.1:{server.server_port}/"

    def stored(self, count):
        numbers = self.rng.standard_normal((count, 512))
        return [row.tobytes() for row in np.clip(np.rint(400 * numbers / np.linalg.norm(numbers, axis=1, keepdims=True)), -127, 127).astype(np.int8)]

    def write(self, name, documents):
        writer = LayerWriter(self.directory / name, name="base", version="1", author_id="builder", written="2024-01-01T00:00:00+00:00", keyword_index=False)
        for n in range(documents):
            writer.source(f"00000000-0000-4000-8000-00000000000{n}", f"Report {n}", "line\n" * 200, attributes={"published": f"202{n}-03-01"},
                          ranges=[(5 * at, 5 * at + 5) for at in range(200)], vectors=self.stored(200), model="stored")
        return Path(writer.seal().path)

    def list(self):
        (self.site / "versions.json").write_text(json.dumps(self.listing))

    def test_a_published_index_is_downloaded_and_takes_the_passages_embedded_since(self):
        out = StringIO()
        with quiet(), redirect_stdout(out), redirect_stderr(StringIO()):
            self.assertEqual(main(["--db", str(self.path), "index-vectors", "--fetch", "--address", self.address]), 0)
        about = json.loads(out.getvalue())
        self.assertEqual((about["indexed"], about["trained_on"], about["through"]), (650, 600, 650))
        self.assertFalse(index_folder(self.path).with_name("research.vectors.part").exists())
        with RecordStore(self.path, as_of="2022-12-31") as db:
            vector = db._db.execute("SELECT vector FROM passage_vectors WHERE passage_key = 450").fetchone()[0]
            self.assertEqual(candidates(db, "anything", embedder=Stored(vector), limit=1)[0][0].start_byte, 5 * 49)
            self.assertEqual(max(open_index(self.path).nearest(vector, as_of=db.as_of)), 600)  # The 2022 report's last passage.

    def test_an_index_that_does_not_fit_this_database_is_refused_and_nothing_is_kept(self):
        other = self.write("other.sqlite", documents=2)  # A first file that numbers its passages differently.
        with quiet():
            index_vectors(other)
        shutil.rmtree(self.site / "base-1.vectors")
        shutil.copytree(index_folder(other), self.site / "base-1.vectors")
        with self.assertRaisesRegex(ValueError, "did not start from that layer's first file"):
            fetch_index(self.path, self.address)
        (self.site / "base-1.vectors" / "days.npy").write_bytes(b"cut short")
        with self.assertRaisesRegex(ValueError, "does not hold a whole index"):
            fetch_index(self.path, self.address)
        for change, message in (({"versions": [{"version": "1", "file": "base-1.sqlite.zst"}]}, "names no index for base"),
                                ({"versions": [{"version": "2", "file": "base-2.sqlite.zst", "vectors": "base-2.vectors/"}]}, "holds no version of base"),
                                ({"versions": [{"version": "1", "file": "f", "vectors": "http://example.invalid/v/"}]}, "names a folder outside its own address")):
            with self.subTest(message):
                (self.site / "versions.json").write_text(json.dumps(self.listing | change))
                with self.assertRaisesRegex(ValueError, message):
                    fetch_index(self.path, self.address)
        with patch.dict(os.environ, {"STATED_FETCH": "0"}), self.assertRaisesRegex(ValueError, "fetching from the web is off"):
            fetch_index(self.path, self.address)
        self.assertEqual(sorted(path.name for path in self.directory.glob("research*")), ["research.sqlite"])
