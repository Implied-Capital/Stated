from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import json

import gzip
from io import BytesIO
from urllib.error import HTTPError, URLError
from uuid import NAMESPACE_URL, uuid5

from stated import Embedder, LayerWriter, RecordStore, Reranker, hosted, retrieve
from stated.embedding import DIMENSIONS
from stated.pull import start_from_catalog
from stated.serve import make_server
from stated.ui.server import prepare_workspace

REPORT, LETTER = "Revenue grew 4% on higher volume.", "Deliveries may be rescheduled."
ACME, REPORT_ID, LETTER_ID = (str(uuid5(NAMESPACE_URL, name)) for name in ("acme", "report", "letter"))


def write(path, documents, *, catalog=False, version="1", embedder=None):
    """A base, or its catalog, of one company's documents: (id, description, parts, published) each."""
    writer = LayerWriter(path, name="base", version=version, author_id="builder", written="2026-12-01T00:00:00+00:00",
                         keyword_index=False, catalog=catalog)
    writer.entity(ACME, "Acme Corp", {"cik": "0000000001"})
    for record_id, description, parts, published in documents:
        ends = [sum(len(part.encode()) for part in parts[:n + 1]) for n in range(len(parts))]
        vectors = {} if embedder is None else {"vectors": embedder.embed(parts), "model": embedder.model}
        writer.source(record_id, description, "".join(parts), about=[ACME], attributes={"published": published},
                      ranges=list(zip([0] + ends, ends)), **vectors)
    return writer.seal()


def folder_on(catalog: Path, path: Path):
    """A research folder started from a catalog file."""
    path.parent.mkdir()
    path.write_bytes(catalog.read_bytes())
    with RecordStore(path) as db:
        db.start_own_layer("fund")


class TextFromServiceTests(unittest.TestCase):
    """A folder that knows two documents by record, hash and length, and reads their text from a service."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.report, self.letter = REPORT_ID, LETTER_ID
        documents = [(REPORT_ID, "Report", (REPORT,), "2024-02-01"), (LETTER_ID, "Letter", (LETTER,), "2024-06-01")]
        write(self.directory / "publisher.sqlite", documents)
        write(self.directory / "catalog.sqlite", documents, catalog=True)
        self.path = self.directory / "folder" / "research.sqlite"
        folder_on(self.directory / "catalog.sqlite", self.path)
        self.cache = self.path.parent / "text-cache"
        self.serve(self.directory / "publisher.sqlite")

    def serve(self, database, megabytes=None):
        self.server = make_server(database)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        settings = {"STATED_SERVICE": f"http://127.0.0.1:{self.server.server_address[1]}/"}
        if megabytes is not None:
            settings["STATED_TEXT_CACHE_MB"] = str(megabytes)
        self.enterContext(patch.dict(os.environ, settings))

    def stop(self):
        """The service is gone, and says so at once: nothing listens at its address."""
        self.server.shutdown()
        self.server.server_close()
        self.enterContext(patch("stated.hosted.sleep"))  # The waits between tries are not part of these tests.

    def cached(self):
        return sorted(path.name for path in self.cache.iterdir()) if self.cache.is_dir() else []

    def test_text_is_fetched_once_checked_and_then_read_from_the_cache(self):
        with RecordStore(self.path) as db:
            self.assertEqual(db.read_source_text(self.report), REPORT)
            self.assertEqual(self.cached(), [sha256(REPORT.encode()).hexdigest()])
            self.stop()  # What was read is still here.
            self.assertEqual(db.read_source_text(self.report[:8], start_byte=8, end_byte=15), "grew 4%")
            self.assertEqual([(s.start_byte, s.end_byte) for s in db.locate_source_text(self.report, "volume")], [(26, 32)])
            with self.assertRaisesRegex(ValueError, "outside source text"):
                db.read_source_text(self.report, start_byte=40)
            with self.assertRaisesRegex(RuntimeError, "could not reach"):
                db.read_source_text(self.letter)
            self.assertEqual(db._db.execute("SELECT count(*) FROM source_content").fetchone()[0], 0)

    def test_a_citation_into_fetched_text_stays_when_the_cache_is_emptied(self):
        with RecordStore(self.path, as_of="2024-06-28") as db:
            finding = db.create("Finding", text="Growth was 4%.", author_id="agent",
                                citations=[{"source_id": self.report, "quote": "grew 4%"}])
            self.assertEqual(finding.attributes["citations"], [
                {"source_id": self.report, "start_byte": 8, "end_byte": 15, "quote": "grew 4%"}])
            for path in self.cache.iterdir():
                path.unlink()
            self.stop()
            cited, = db.cited_by(self.report).citations
            self.assertEqual((cited.record.id, cited.start_byte, cited.end_byte), (finding.id, 8, 15))

    def test_the_cutoff_is_applied_before_anything_is_asked(self):
        with RecordStore(self.path, as_of="2024-03-01") as db:
            self.assertEqual(db.read_source_text(self.report), REPORT)
            with self.assertRaisesRegex(KeyError, "not visible as of 2024-03-01"):
                db.read_source_text(self.letter)
        self.assertEqual(self.cached(), [sha256(REPORT.encode()).hexdigest()])

    def test_the_least_recently_read_text_leaves_a_full_cache_and_comes_back(self):
        self.serve(self.directory / "publisher.sqlite", megabytes=0.00004)  # 40 bytes: room for one of them.
        with RecordStore(self.path) as db:
            self.assertEqual(db.read_source_text(self.report), REPORT)
            self.assertEqual(db.read_source_text(self.letter), LETTER)
            self.assertEqual(self.cached(), [sha256(LETTER.encode()).hexdigest()])
            self.assertEqual(db.read_source_text(self.report), REPORT)
            self.assertEqual(self.cached(), [sha256(REPORT.encode()).hexdigest()])

    def test_text_that_does_not_match_the_hash_is_refused_and_not_kept(self):
        write(self.directory / "other.sqlite", [(REPORT_ID, "Report", ("Revenue grew 9% on higher volume.",), "2024-02-01")])
        self.serve(self.directory / "other.sqlite")
        with RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "does not match the hash"):
                db.read_source_text(self.report)
            with self.assertRaises(KeyError):  # The other service has no such document.
                db.read_source_text(self.letter)
        self.assertEqual(self.cached(), [])

    def test_the_base_layers_own_service_is_asked_unless_another_is_named(self):
        address = os.environ["STATED_SERVICE"]
        with patch.dict(os.environ, {"STATED_SERVICE": ""}), patch("stated.hosted.SERVICE", address):
            with RecordStore(self.path) as db:
                self.assertEqual(db.read_source_text(self.report), REPORT)

    def test_with_reading_from_a_service_off_text_not_held_is_missing(self):
        with patch.dict(os.environ, {"STATED_SERVICE": "0"}), RecordStore(self.path) as db:
            with self.assertRaises(KeyError):
                db.read_source_text(self.report)
            with self.assertRaises(KeyError):
                db.locate_source_text(self.report, "volume")
        with patch.dict(os.environ, {"STATED_SERVICE": "ftp://example"}), RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "http or https"):
                db.read_source_text(self.report)


class Marks(Embedder):
    """A stand-in model: a text's vector starts with the number written in it, in hundredths."""
    model = "marks"

    def _embed(self, texts):
        return [[int(text.split()[-1]) / 100] + [0.0] * (DIMENSIONS - 1) for text in texts]


class Needles(Reranker):
    def _score(self, query, segments):
        return [0.9 if "needle" in segment.text else 0.05 for segment in segments]


class SearchFromServiceTests(unittest.TestCase):
    """A folder that holds a company's documents by record alone, and searches them through a service."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.company, self.report, self.letter = ACME, REPORT_ID, LETTER_ID
        documents = [(REPORT_ID, "Report", ("needle 29\n", "bridge 1\n", "needle 28\n", "unrelated 2\n"), "2024-02-01"),
                     (LETTER_ID, "Letter", ("needle 27\n",), "2024-06-01")]
        write(self.directory / "publisher.sqlite", documents, embedder=Marks())
        write(self.directory / "catalog.sqlite", documents, catalog=True, embedder=Marks())
        self.path = self.directory / "folder" / "research.sqlite"
        folder_on(self.directory / "catalog.sqlite", self.path)
        self.log = self.directory / "queries.jsonl"
        self.server = make_server(self.directory / "publisher.sqlite", embedder=Marks(), log=self.log)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.enterContext(patch.dict(os.environ, {"STATED_SERVICE": f"http://127.0.0.1:{self.server.server_address[1]}"}))

    def find(self, db, **scope):
        return retrieve(db, "find 30", reranker=Needles(), count_tokens=len, **scope)

    def test_a_document_held_elsewhere_is_searched_by_the_service_and_cut_into_excerpts_here(self):
        with RecordStore(self.path) as db:
            result = self.find(db, source_ids=[self.report[:8]], candidate_limit=2)
            self.assertEqual(result.stage_one, "service: embedding")
            self.assertEqual([s.segment.text for s in result.scored_passages], ["needle 29\n", "needle 28\n"])
            excerpt, = result.excerpts  # The passage between the two hits came with them, so they join.
            self.assertEqual((excerpt.segment.source_id, excerpt.segment.text), (self.report, "needle 29\nbridge 1\nneedle 28\n"))
            self.assertEqual(db._db.execute("SELECT count(*) FROM passages").fetchone()[0], 0)
        asked, = (json.loads(line) for line in self.log.read_text().splitlines())
        self.assertEqual((asked["query"], asked["filings"], asked["as_of"]), ("find 30", [self.report], None))

    def test_a_company_search_covers_documents_here_and_elsewhere_at_the_cutoff(self):
        with RecordStore(self.path) as db:
            own = db.ingest_source(description="My note", document_text="needle 5\n", author_id="me",
                                   attributes={"published": "2024-01-10"})
            db.chunk_source(own.id)
            db.create_link(own.id, self.company, "about", author_id="me")
            result = self.find(db, about=self.company)
            self.assertEqual(result.stage_one, "every passage; service: every passage")
            self.assertEqual({e.segment.source_id for e in result.excerpts}, {own.id, self.report, self.letter})
        with RecordStore(self.path, as_of="2024-03-01") as db:
            self.assertEqual({e.segment.source_id for e in self.find(db, about=self.company).excerpts}, {own.id, self.report})
            # What a service returns for a document this folder does not show at its cutoff is dropped.
            late = ((self.letter, 0, 10, "needle 27\n"), (self.report, 0, 10, "needle 29\n"))
            with patch("stated.retrieval.search_service", return_value=(late, (), "embedding")):
                self.assertEqual({e.segment.source_id for e in self.find(db, about=self.company).excerpts}, {own.id, self.report})
        self.assertEqual([json.loads(line)["company"] for line in self.log.read_text().splitlines()], [self.company] * 2)

    def test_a_search_of_everything_asks_a_service_that_answers_one(self):
        with RecordStore(self.path) as db:
            own = db.ingest_source(description="My note", document_text="needle 5\n", author_id="me", attributes={"published": "2024-01-10"})
            db.chunk_source(own.id)
            result = self.find(db)
            self.assertEqual(result.stage_one, "keyword; service: embedding")
            self.assertEqual({e.segment.source_id for e in result.excerpts}, {self.report, self.letter})  # "find 30" shares no word with the note.
            self.assertEqual({e.segment.source_id for e in retrieve(db, "needle 30", reranker=Needles(), count_tokens=len).excerpts},
                             {own.id, self.report, self.letter})
        with RecordStore(self.path, as_of="2024-03-01") as db:
            self.assertEqual({e.segment.source_id for e in self.find(db).excerpts}, {self.report})
            # What a service returns for a document this folder does not show at its cutoff, or does not know, is dropped.
            late = ((self.letter, 0, 10, "needle 27\n"), ("00000000-0000-0000-0000-000000000000", 0, 9, "needle 1\n"), (self.report, 0, 10, "needle 29\n"))
            with patch("stated.retrieval.search_service", return_value=(late, (), "embedding")):
                self.assertEqual({e.segment.source_id for e in self.find(db).excerpts}, {self.report})
        asked = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([(e["company"], e["filings"], e["as_of"]) for e in asked], [(None, [], None), (None, [], None), (None, [], "2024-03-01")])
        # A service that does not say it answers such a search, as an earlier one does not, is not asked.
        with patch("stated.retrieval.searches_everything", return_value=False), RecordStore(self.path) as db:
            self.assertEqual((self.find(db).stage_one, self.find(db).excerpts), ("keyword", ()))
        self.assertEqual(len(self.log.read_text().splitlines()), 3)

    def test_without_a_service_only_documents_held_here_are_searched(self):
        with patch.dict(os.environ, {"STATED_SERVICE": "0"}), RecordStore(self.path) as db:
            self.assertEqual(self.find(db, about=self.company).excerpts, ())
            self.assertEqual(db.text_held([self.report, self.letter[:8]]), ((), (self.report, self.letter)))
        self.assertFalse(self.log.exists())
        self.server.shutdown()
        self.server.server_close()
        with patch("stated.hosted.sleep"), RecordStore(self.path) as db, self.assertRaisesRegex(RuntimeError, "could not reach"):
            self.find(db, about=self.company)


class Service:
    """A service that gives each answer in turn: an HTTP status with its headers, an exception, or a body."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def __call__(self, request, timeout):
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            status, headers = answer
            raise HTTPError(request.full_url, status, "", headers, BytesIO(b""))
        if isinstance(answer, Exception):
            raise answer
        return BytesIO(json.dumps(answer).encode())


class TryAgainTests(unittest.TestCase):
    """A read the service did not answer is asked again after a wait, a few times, before it is an error."""

    def setUp(self):
        self.waits = []
        self.enterContext(patch("stated.hosted.sleep", self.waits.append))
        self.enterContext(patch("stated.hosted.random", lambda: 0.5))  # Each wait is exactly its step.

    def ask(self, service):
        return hosted.fetch_text("http://service", "report", open_url=service)

    def test_a_busy_or_unreachable_service_is_asked_again_with_longer_waits(self):
        service = Service((503, {}), URLError("refused"), TimeoutError("timed out"), {"text": "Volume grew 4%."})
        self.assertEqual(self.ask(service), b"Volume grew 4%.")
        self.assertEqual((service.asked, self.waits), (4, [1, 2, 4]))

    def test_the_wait_a_service_asks_for_is_kept_up_to_a_limit(self):
        service = Service((429, {"Retry-After": "9"}), (429, {"Retry-After": "600"}), (429, {"Retry-After": "soon"}), {"text": ""})
        self.ask(service)
        self.assertEqual(self.waits, [9, 30, 4])

    def test_after_the_last_try_the_failure_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "could not reach http://service: refused"):
            self.ask(Service(*[URLError("refused")] * 4))
        with self.assertRaisesRegex(RuntimeError, "refused the request: HTTP 502"):
            self.ask(Service(*[(502, {})] * 4))
        self.assertEqual(self.waits, [1, 2, 4] * 2)

    def test_an_answer_that_would_not_change_is_not_asked_for_twice(self):
        for status, error in ((404, KeyError), (400, RuntimeError)):
            service = Service((status, {}), {"text": ""})
            with self.assertRaises(error):
                self.ask(service)
            self.assertEqual((service.asked, self.waits), (1, []))


class StartFromCatalogTests(unittest.TestCase):
    """A new research folder starts from the catalog an address lists, and follows the same change files."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.site = self.directory / "site"
        (self.site / "changes").mkdir(parents=True)
        first = [(REPORT_ID, "Report", (REPORT,), "2024-02-01")]
        write(self.directory / "catalog.sqlite", first, catalog=True)
        (self.site / "base-1-catalog.sqlite.gz").write_bytes(gzip.compress((self.directory / "catalog.sqlite").read_bytes()))
        change = write(self.directory / "change.sqlite", [(LETTER_ID, "Letter", (LETTER,), "2024-06-01")], version="2")
        packed = gzip.compress(Path(change.path).read_bytes())
        (self.site / "changes" / "base-2.sqlite.gz").write_bytes(packed)
        self.listing = {"layer": "base", "versions": [
            {"version": "1", "file": "base-1.sqlite.zst", "catalog": "base-1-catalog.sqlite.gz"},
            {"version": "2", "follows": "1", "file": "changes/base-2.sqlite.gz", "sha256": sha256(packed).hexdigest()}]}
        (self.site / "versions.json").write_text(json.dumps(self.listing))
        from functools import partial
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *arguments):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(self.site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f"http://127.0.0.1:{server.server_port}/"
        self.enterContext(patch.dict(os.environ, {"STATED_FETCH": "", "STATED_SERVICE": "0"}))

    def test_a_folder_starts_from_the_catalog_and_is_brought_to_the_latest_version(self):
        path = self.directory / "folder" / "research.sqlite"
        path.parent.mkdir()
        started = start_from_catalog(path, self.address, layer="fund")
        self.assertEqual((started.layer, started.was, started.version), ("base", "1", "2"))
        with RecordStore(path) as db:
            self.assertEqual([(l.name, l.version, l.writable, l.catalog) for l in db.layers()],
                             [("fund", "", True, False), ("base", "2", False, True)])
            self.assertEqual([r.id for r in db.sources_about(ACME).records], [LETTER_ID, REPORT_ID])
            self.assertEqual(db._db.execute("SELECT count(*) FROM source_content").fetchone()[0], 0)
        with self.assertRaisesRegex(ValueError, "already exists"):
            start_from_catalog(path, self.address)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir() if ".part" in p.name), [])

    def test_the_app_starts_a_new_folder_this_way_and_says_where_filings_are_read_from(self):
        db_path, notes = prepare_workspace(self.directory / "mine" / "research.sqlite", catalog_from=self.address)
        self.assertIn("on the base layer's catalog, version 2", notes[0])
        self.assertIn("logs the questions searched", notes[1])
        self.assertEqual(prepare_workspace(db_path, catalog_from=self.address)[1], [])  # Nothing to do the second time.
        self.assertIn("No base layer yet", prepare_workspace(self.directory / "bare" / "research.sqlite")[1][1])

    def test_an_address_with_no_catalog_or_out_of_reach_starts_nothing(self):
        del self.listing["versions"][0]["catalog"]
        (self.site / "versions.json").write_text(json.dumps(self.listing))
        path = self.directory / "none" / "research.sqlite"
        path.parent.mkdir()
        with self.assertRaisesRegex(ValueError, "lists no catalog"):
            start_from_catalog(path, self.address)
        with self.assertRaisesRegex(ValueError, "could not fetch.*run with --empty"):
            prepare_workspace(self.directory / "off" / "research.sqlite", catalog_from="http://127.0.0.1:9/")
        with patch.dict(os.environ, {"STATED_FETCH": "0"}), self.assertRaisesRegex(ValueError, "fetching from the web is off"):
            start_from_catalog(path, self.address)
        self.assertFalse(path.exists())

    def test_failed_initial_downloads_leave_no_workspace_and_can_retry(self):
        path = self.directory / "workspace.sqlite"
        catalog = self.site / self.listing["versions"][0]["catalog"]
        complete = catalog.read_bytes()
        catalog.write_bytes(complete[:-4])
        with self.assertRaisesRegex(ValueError, "incomplete gzip"):
            start_from_catalog(path, self.address)
        self.assertFalse(path.exists())
        catalog.write_bytes(complete)
        for change, error in (({"layer": "wrong"}, "expected wrong version 1"),
                              ({"versions": [self.listing["versions"][0],
                                             self.listing["versions"][1] | {"sha256": "0" * 64}]}, "hash")):
            (self.site / "versions.json").write_text(json.dumps(self.listing | change))
            with self.assertRaisesRegex(ValueError, error):
                start_from_catalog(path, self.address)
            self.assertFalse(path.exists())
        (self.site / "versions.json").write_text(json.dumps(self.listing))
        self.assertEqual(start_from_catalog(path, self.address).version, "2")


if __name__ == "__main__":
    unittest.main()
