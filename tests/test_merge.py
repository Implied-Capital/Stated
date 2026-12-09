import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from stated import Merge, RecordStore


class MergeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        with RecordStore(self.folder / "publisher.sqlite", layer="base") as db:
            self.base_vantage = db.create("Entity", text="Vantage Data Centers (Vantage)", author_id="base",
                                          attributes={"aliases": ["Vantage"]}).id
            db.export_layer(self.folder / "base.sqlite", version="2026.10.01")
        self.db_path = self.folder / "research.sqlite"
        with RecordStore(self.db_path, layer="fund", as_of="2024-06-28") as db:
            db.attach_layer(self.folder / "base.sqlite")
            self.keep = db.create("Entity", text="Related Digital (Related Companies)", author_id="a",
                                  attributes={"aliases": ["Related Digital Infrastructure"]}).id
            self.dup = db.create("Entity", text="Related Digital, developer of the Frontier campus", author_id="b",
                                 attributes={"aliases": ["Related"]}).id
            self.finding = db.create("Finding", text="Related built the Frontier campus.", author_id="b").id
            self.question = db.create("Finding", text="Who finances Related?", author_id="b").id
            db.create_link(self.finding, self.dup, "about", author_id="b")  # Moves.
            db.create_link(self.dup, self.question, "raises", author_id="b")  # Moves.
            db.create_link(self.finding, self.keep, "about", author_id="a")  # Already there: the duplicate's is dropped.
            self.pair = db.create_link(self.keep, self.dup, "relates_to", author_id="a").id  # Between the two: stays.

    def test_a_duplicate_is_folded_into_the_kept_record(self):
        with RecordStore(self.db_path, as_of="2024-06-28") as db:
            result = db.merge(self.keep, self.dup, author_id="review")
            self.assertEqual(result, Merge(self.keep, self.dup, 1, 1))
            kept = db.read(self.keep)
            self.assertEqual(kept.attributes["aliases"], ["Related Digital Infrastructure", "Related", "Related Digital"])
            retired = db.read(self.dup)
            self.assertEqual((retired.attributes["status"], retired.text),
                             ("superseded", "Related Digital, developer of the Frontier campus"))
            self.assertIn(f"Duplicate of Entity {self.keep}", retired.attributes["status_reason"])
            links = {(l.from_id, l.to_id, l.relation) for l in db.connections(self.dup, limit=50).links}
            self.assertEqual(links, {(self.finding, self.dup, "about"), (self.keep, self.dup, "relates_to"),
                                     (self.keep, self.dup, "supersedes")})
            self.assertIn((self.keep, self.question, "raises"), {(l.from_id, l.to_id, l.relation)
                                                                  for l in db.connections(self.keep, limit=50).links})
            with self.assertRaisesRegex(ValueError, "already superseded"):
                db.merge(self.keep, self.dup, author_id="review")

    def test_a_record_is_folded_only_from_where_it_was_written(self):
        with RecordStore(self.db_path) as db:  # Two Entities a loader wrote, and a filing about the duplicate.
            keep = db.create("Entity", text="Frontier Power", author_id="a").id
            dup = db.create("Entity", text="Frontier Power LLC", author_id="a").id
            source = db.ingest_source(description="A filing", document_text="Frontier Power.", author_id="a",
                                      attributes={"published": "2024-01-02"}).id
            db.create_link(source, dup, "about", author_id="a")
        with RecordStore(self.db_path, as_of="2024-06-28") as db:  # A run's Finding about the duplicate.
            finding = db.create("Finding", text="Frontier Power sells to Related.", author_id="b").id
            db.create_link(finding, dup, "about", author_id="b")
            with self.assertRaisesRegex(ValueError, "written without a cutoff and cannot be edited as of 2024-06-28"):
                db.merge(keep, dup, author_id="review")
            self.assertEqual(len(db.connections(keep, limit=50).links), 0)  # Refused before anything moved.
            # The run's own duplicate folds into a loader's Entity, which it leaves as it is.
            own = db.create("Entity", text="Frontier Power (developer)", author_id="b").id
            self.assertEqual(db.merge(keep, own, author_id="review"), Merge(keep, own, 0, 0))
            self.assertNotIn("aliases", db.read(keep).attributes)
        links = lambda db, record: {(l.from_id, l.to_id, l.relation) for l in db.connections(record, limit=50).links}
        with RecordStore(self.db_path) as db:
            # The filing's link moves; the Finding's was written at a cutoff and stays where its reader saw it.
            self.assertEqual(db.merge(keep, dup, author_id="review"), Merge(keep, dup, 1, 1))
            self.assertEqual(db.read(dup).attributes["status"], "superseded")
            self.assertEqual(db.read(keep).attributes["aliases"], ["Frontier Power LLC"])
            self.assertEqual(links(db, dup), {(finding, dup, "about"), (keep, dup, "supersedes")})
            self.assertEqual(links(db, keep), {(source, keep, "about"), (keep, dup, "supersedes"), (keep, own, "supersedes")})
            # And what a run wrote is not folded without its cutoff.
            with self.assertRaisesRegex(ValueError, "written as of 2024-06-28 and cannot be edited without a cutoff"):
                db.merge(self.keep, self.dup, author_id="review")
            self.assertNotIn("status", db.read(self.dup).attributes)
            self.assertNotIn((self.keep, self.dup, "supersedes"), links(db, self.dup))

    def test_the_kept_record_may_be_in_the_base_layer(self):
        with RecordStore(self.db_path, as_of="2024-06-28") as db:
            dup = db.create("Entity", text="Vantage Data Centers (Vantage; private)", author_id="b").id
            db.create_link(self.finding, dup, "about", author_id="b")
            self.assertEqual(db.merge(self.base_vantage, dup, author_id="review"), Merge(self.base_vantage, dup, 1, 0))
            self.assertEqual(db.read(self.base_vantage).attributes["aliases"], ["Vantage"])  # Read-only: untouched.
            self.assertEqual(db.read(dup).attributes["status"], "superseded")
            self.assertEqual([l.relation for l in db.connections(self.base_vantage, limit=50).links], ["about", "supersedes"])

    def test_what_cannot_be_merged(self):
        with RecordStore(self.db_path) as db:
            source = db.ingest_source(description="A filing", document_text="text", author_id="a").id
            for keep, dup, message in ((self.keep, self.keep, "the same record"), (self.keep, self.finding, "same kind"),
                                       (source, source, "the same record"), (self.dup, self.base_vantage, "writable")):
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    db.merge(keep, dup, author_id="review")
            with self.assertRaises(KeyError):
                db.merge(self.keep, "missing", author_id="review")

    def test_the_command(self):
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "OPENROUTER_API_KEY": "", "OPENAI_API_KEY": ""}
        result = subprocess.run([sys.executable, "-m", "stated", "--db", str(self.db_path), "--as-of", "2024-06-28",
                                 "merge", self.keep[:8], self.dup[:8], "--input", "-"],
                                input=json.dumps({"author_id": "review"}), text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"keep_id": self.keep, "duplicate_id": self.dup, "moved": 1, "dropped": 1})


if __name__ == "__main__":
    unittest.main()
