from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.serve import make_server

REPORT, LETTER = "Revenue grew 4% on higher volume.", "Deliveries may be rescheduled."


class TextFromServiceTests(unittest.TestCase):
    """A folder that knows two documents by record, hash and length, and reads their text from a service."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        with RecordStore(self.directory / "publisher.sqlite", layer="base") as publisher:
            held = {"redistributable": False}  # Published without text, as a catalog of documents is.
            self.report = publisher.ingest_source(description="Report", document_text=REPORT, author_id="p",
                                                  attributes=held | {"published": "2024-02-01"}).id
            self.letter = publisher.ingest_source(description="Letter", document_text=LETTER, author_id="p",
                                                  attributes=held | {"published": "2024-06-01"}).id
            publisher.export_layer(self.directory / "catalog.sqlite", version="1")
        (self.directory / "folder").mkdir()
        self.path = self.directory / "folder" / "research.sqlite"
        with RecordStore(self.path) as db:
            db.attach_layer(self.directory / "catalog.sqlite")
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
        with RecordStore(self.path) as db:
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
        with RecordStore(self.directory / "other.sqlite", layer="base") as other:
            other._db.execute(
                "INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)"
                " VALUES (?, 'Source', 'Report', '{}', 'p', 'p', 'now', '2024-02-01', 1)", (self.report,))
            other._db.execute("INSERT INTO source_content (source_key, text_utf8, text_sha256) VALUES (1, ?, ?)",
                              (b"Revenue grew 9% on higher volume.", sha256(b"Revenue grew 9% on higher volume.").hexdigest()))
        self.serve(self.directory / "other.sqlite")
        with RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "does not match the hash"):
                db.read_source_text(self.report)
            with self.assertRaises(KeyError):  # The other service has no such document.
                db.read_source_text(self.letter)
        self.assertEqual(self.cached(), [])

    def test_without_a_service_text_not_held_is_missing_as_before(self):
        with patch.dict(os.environ, {"STATED_SERVICE": ""}), RecordStore(self.path) as db:
            with self.assertRaises(KeyError):
                db.read_source_text(self.report)
            with self.assertRaises(KeyError):
                db.locate_source_text(self.report, "volume")
        with patch.dict(os.environ, {"STATED_SERVICE": "ftp://example"}), RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "http or https"):
                db.read_source_text(self.report)


if __name__ == "__main__":
    unittest.main()
