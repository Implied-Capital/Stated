from contextlib import closing
import json
import os
from pathlib import Path
from stated._sqlite import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore


class ReadOnlyTests(unittest.TestCase):
    """A read-only store reads what any store reads and writes nothing: what a session that only answers is given."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.company = db.create("Entity", text="PowerFrame (fictional)", author_id="seed")
            self.source = db.ingest_source(description="Filing", document_text="Customers may defer deliveries.",
                                           author_id="seed", attributes={"published": "2024-01-02"})
            db.chunk_source(self.source.id)
            self.about = db.create_link(self.source.id, self.company.id, "about", author_id="seed")
            db.define_feature(author_id="seed", key="deferrals", type="boolean",
                              instructions="Whether customers may defer deliveries.")
        with RecordStore(self.path, as_of="2024-06-28") as db:
            self.finding = db.create("Finding", text="Deliveries can slip.", author_id="agent",
                                     attributes={"basis": "disclosed"},
                                     citations=[{"source_id": self.source.id, "quote": "defer deliveries"}])
        self.db = RecordStore(self.path, read_only=True)
        self.addCleanup(self.db.close)

    def rows(self):
        with closing(sqlite3.connect(self.path)) as sql:
            return tuple(sql.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                         for table in ("records", "links", "features", "passages", "document_context"))

    def test_it_reads_what_any_store_reads(self):
        self.assertEqual(self.db.read(self.finding.id), self.finding)
        self.assertEqual([r.id for r in self.db.search_records("deliveries slip")], [self.finding.id])
        self.assertEqual(self.db.read_source_text(self.source.id), "Customers may defer deliveries.")
        self.assertEqual([m.start_byte for m in self.db.locate_source_text(self.source.id, "defer")], [14])
        self.assertEqual([c.record.id for c in self.db.cited_by(self.source.id).citations], [self.finding.id])
        self.assertEqual({r.record.id for r in self.db.expand([self.company.id], depth=2).reached},
                         {self.company.id, self.source.id, self.finding.id})
        self.assertEqual([f.key for f in self.db.list_features()], ["deferrals"])
        self.assertEqual(self.db.resolve_id(self.finding.id[:8]), self.finding.id)
        with RecordStore(self.path, as_of="2024-01-01", read_only=True) as then:  # A cutoff filters it as any other.
            with self.assertRaisesRegex(KeyError, "not visible as of 2024-01-01"):
                then.read(self.source.id)

    def test_every_write_is_refused(self):
        before = self.rows()
        dated = RecordStore(self.path, as_of="2024-06-28", read_only=True)
        self.addCleanup(dated.close)
        writes = {
            "an Entity": lambda: self.db.create("Entity", text="A lender", author_id="agent"),
            "a Source": lambda: self.db.ingest_source(description="A page", document_text="New.", author_id="agent"),
            "a table": lambda: self.db.ingest_table(description="Prices", table_text="a,b\n1,2\n", author_id="agent",
                                                    attributes={"published": "2024-01-02"}),
            "a link": lambda: self.db.create_link(self.company.id, self.source.id, "relates_to", author_id="agent"),
            "an edit": lambda: self.db.patch(self.company.id, author_id="agent", text="Renamed"),
            "a link edit": lambda: self.db.patch_link(self.about.id, author_id="agent", explanation="Subject."),
            "passages": lambda: self.db.chunk_source(self.source.id),
            "document context": lambda: self.db.set_document_context(self.source.id, title="Filing", summary="Terms.",
                                                                     author_id="agent"),
            "a definition": lambda: self.db.define_feature(author_id="agent", key="other", type="boolean",
                                                           instructions="Anything."),
            "a schedule": lambda: self.db.schedule_feature("deferrals", every="month", start="2024-01-31"),
            "a Finding at a cutoff": lambda: dated.create("Finding", text="Later.", author_id="agent"),
            "a batch at a cutoff": lambda: dated.contribute(author_id="agent", records=[
                {"ref": "f", "kind": "Finding", "text": "Later."}]),
            "a new layer": lambda: self.db.start_own_layer("fund"),
        }
        for name, write in writes.items():
            with self.subTest(write=name), self.assertRaisesRegex(PermissionError, "this store is read-only"):
                write()
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):  # Whatever does not begin a write as the store does.
            self.db._db.execute("DELETE FROM records")
        self.assertEqual(self.rows(), before)

    def test_it_sees_what_others_write_meanwhile(self):
        with RecordStore(self.path) as writer:
            lender = writer.create("Entity", text="A lender", author_id="seed")
        self.assertEqual(self.db.read(lender.id), lender)

    def test_it_needs_a_database_that_exists(self):
        missing = self.path.with_name("missing.sqlite")
        with self.assertRaisesRegex(ValueError, "needs a database that exists"):
            RecordStore(missing, read_only=True)
        self.assertFalse(missing.exists())  # Opening it did not create it.
        empty = self.path.with_name("empty.sqlite")
        empty.touch()
        for path in (empty, ":memory:"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "needs a database that exists"):
                RecordStore(path, read_only=True)
        self.assertEqual(empty.stat().st_size, 0)
        with self.assertRaisesRegex(ValueError, "read_only must be a boolean"):
            RecordStore(self.path, read_only="yes")


class ReadOnlyCommandTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "research.sqlite"
        with RecordStore(self.path) as db:
            self.company = db.create("Entity", text="PowerFrame (fictional)", author_id="seed")
        self.env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "OPENROUTER_API_KEY": "",
                    "OPENAI_API_KEY": ""}
        self.env.pop("STATED_READ_ONLY", None)

    def run_cli(self, *arguments, payload=None, env=None):
        result = subprocess.run([sys.executable, "-m", "stated", "--db", str(self.path), *arguments],
                                input=None if payload is None else json.dumps(payload), text=True, capture_output=True,
                                cwd=self.directory, env={**self.env, **(env or {})})
        return result.returncode, json.loads(result.stdout or result.stderr)

    def test_reads_run_and_every_other_command_is_refused(self):
        entity = {"text": "A lender", "author_id": "agent"}
        for how in ({"arguments": ("--read-only",)}, {"env": {"STATED_READ_ONLY": "1"}}):
            arguments, env = how.get("arguments", ()), how.get("env")
            with self.subTest(how=how):
                self.assertEqual(self.run_cli(*arguments, "get", self.company.id[:8], env=env)[1]["text"],
                                 "PowerFrame (fictional)")
                self.assertEqual(len(self.run_cli(*arguments, "search", "PowerFrame", env=env)[1]["records"]), 1)
                for command in (("create", "Entity", "--input", "-"), ("contribute", "--input", "-"), ("init",),
                                ("define-feature", "--input", "-"), ("ingest", "page.txt", "--input", "-"),
                                ("run-features", "deferrals", "--subject", self.company.id), ("pull",), ("ui",)):
                    status, error = self.run_cli(*arguments, *command, payload=entity, env=env)
                    self.assertEqual(status, 1, command)
                    self.assertIn(f"{command[0]} is not available in a read-only session", error["error"])
        # The environment's switch belongs to whoever started the session: no command turns it off.
        self.assertEqual(self.run_cli("list", "--kind", "Entity")[1]["records"][0]["id"], self.company.id)
        with RecordStore(self.path) as db:
            self.assertEqual(db.list_records().records, (self.company,))


if __name__ == "__main__":
    unittest.main()
