from unittest.mock import patch
import os
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import shutil
from stated._sqlite import sqlite3
from tempfile import TemporaryDirectory
import unittest
from uuid import NAMESPACE_URL, uuid5

from stated import Embedder, LayerWriter, RecordStore
from stated.embedding import DIMENSIONS
from stated.retrieval import candidates

ACME, BOLT, REPORT, LETTER, NOTICE = (str(uuid5(NAMESPACE_URL, name)) for name in ("acme", "bolt", "report", "letter", "notice"))
VECTOR = bytes([5]) * DIMENSIONS


class Fives(Embedder):
    model = "test-model"

    def _embed(self, texts):
        return [[0.0125] * DIMENSIONS for _ in texts]


class LayerChangeTests(unittest.TestCase):
    """A workspace started from a base file is brought forward by files that hold only what is new."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "research.sqlite"
        base = self.writer("base-1.sqlite", "2026.11.24")
        base.entity(ACME, "Acme Corp", {"cik": "0000000001"})
        self.document(base, REPORT, "Acme Corp 10-K filed 2024-02-01", "Net sales rose.\n\nCosts fell.", "2024-02-01T21:05:00Z", [ACME])
        self.first = base.seal()
        shutil.copy(self.first.path, self.path)
        with RecordStore(self.path) as db:
            db.start_own_layer("fund")

    def writer(self, name, version, written="2026-11-25T00:00:00+00:00"):
        return LayerWriter(self.directory / name, name="base", version=version, author_id="builder", written=written, keyword_index=False)

    def document(self, writer, record_id, description, text, published, about):
        writer.source(record_id, description, text, about=about, attributes={"published": published},
                      ranges=[(0, len(text.encode()))], vectors=[VECTOR], model="test-model")

    def day(self, name="base-2.sqlite", version="2026.11.25", acme="Acme Corp"):
        """The next day's file: one new document about a company the base holds and one it does not."""
        change = self.writer(name, version, written="2026-11-26T00:00:00+00:00")
        change.entity(ACME, acme, {"cik": "0000000001"})  # Repeated so the new document's link has its end.
        change.entity(BOLT, "Bolt Inc", {"cik": "0000000002"})
        self.document(change, LETTER, "Acme Corp 8-K filed 2026-11-25", "Acme and Bolt agreed to merge.", "2026-11-25T13:00:00Z", [ACME, BOLT])
        return change.seal()

    def test_map_change_needs_the_new_base_party_and_resolves_members_in_both_directions(self):
        first, second = self.directory / "map1.sqlite", self.directory / "map2.sqlite"
        builder = self.directory / "builder.sqlite"
        with RecordStore(builder, layer="map") as publisher:
            publisher.attach_layer(self.first.path)
            publisher.export_layer(first, version="1")
            publisher.apply_layer_changes(self.day().path, follows="2026.11.24")
            parties = publisher.define_feature(key="parties", type="count", instructions="Merger partners.", author_id="r")
        with RecordStore(builder, as_of="2026-11-25") as dated:
            dated.contribute(author_id="agent", records=[
                {"ref": "partner", "kind": "Variable", "text": "Partner", "attributes": {
                    "key": f"merger:{BOLT}", "set": parties.id, "kind": "merger", "value": None},
                 "citations": [{"source_id": LETTER, "quote": "agreed to merge"}]},
                {"ref": "count", "kind": "Variable", "text": "Count", "attributes": {
                    "key": "parties", "feature": parties.id, "value": 1}}],
                links=[{"from_id": ref, "to_id": ACME, "relation": "about"} for ref in ("partner", "count")] +
                      [{"from_id": "partner", "to_id": BOLT, "relation": "with"}])
            dated.export_layer(second, version="2", base_layer="base")
        with RecordStore(self.path) as reader:
            reader.attach_layer(first)
            before = reader.layers()
            with self.assertRaisesRegex(ValueError, "missing reference"):
                reader.apply_layer_changes(second, follows="1")
            self.assertEqual(reader.layers(), before)
            self.assertEqual(reader.list_features(), ())
            reader.apply_layer_changes(self.directory / "base-2.sqlite", follows="2026.11.24")
            reader.apply_layer_changes(second, follows="1")
            self.assertEqual(reader.relationships(ACME)[0].other_id, BOLT)
            self.assertEqual(reader.relationships(BOLT)[0].subject, "Acme Corp")
            self.assertEqual(reader.feature_values("parties").values[0]["value"], 1)
        with RecordStore(self.path, as_of="2026-11-24") as prior:
            self.assertEqual(prior.relationships(ACME), ())

    def test_a_change_file_adds_what_is_new_and_leaves_the_rest_as_it_was(self):
        with closing(sqlite3.connect(self.path)) as raw:
            before = raw.execute("SELECT * FROM records ORDER BY record_key").fetchall()
        change = self.day()
        with RecordStore(self.path) as db:
            applied = db.apply_layer_changes(change.path, follows="2026.11.24")
            self.assertEqual((applied.name, applied.version, applied.records, applied.links, applied.review),
                             ("base", "2026.11.25", {"added": 2, "updated": 0, "removed": 0, "kept": 0}, {"added": 2, "updated": 0, "removed": 0}, {}))
            self.assertEqual([(layer.name, layer.version, layer.writable, layer.keyword_index) for layer in db.layers()],
                             [("fund", "", True, True), ("base", "2026.11.25", False, False)])
            # The layer's hash now names the base and the change applied to it.
            chained = sha256(f"{self.first.content_sha256}\n{change.content_sha256}".encode()).hexdigest()
            self.assertEqual((applied.content_sha256, db.layers()[1].content_sha256), (chained, chained))
            self.assertEqual(db.read_source_text(LETTER), "Acme and Bolt agreed to merge.")
            self.assertEqual((db.source_ids_about(ACME), db.source_ids_about(BOLT)), ((REPORT, LETTER), (LETTER,)))
            self.assertEqual(db.count_passages([REPORT, LETTER]), (2, 2))  # Each new passage came with its embedding.
            self.assertEqual(candidates(db, "merger", source_ids=[REPORT, LETTER], embedder=Fives(), limit=1)[1], "embedding")
            self.assertEqual(db.search_documents("merge"), ())  # The layer has no keyword index, and gained none.
            with RecordStore(self.path, as_of="2026-11-25") as dated:  # The day of the filing it cites.
                mine = dated.create("Finding", text="A merger was agreed.", author_id="agent", citations=[{"source_id": LETTER, "quote": "agreed to merge"}])
            self.assertEqual(mine.attributes["citations"][0]["source_id"], LETTER)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "read-only layer"):  # The base takes no writes again.
                db._db.execute("UPDATE records SET text = 'Mine' WHERE id = ?", (ACME,))
        with closing(sqlite3.connect(self.path)) as raw:  # What the layer held is untouched, stamps and all.
            self.assertEqual(raw.execute("SELECT * FROM records ORDER BY record_key").fetchall()[:len(before)], before)
        with RecordStore(self.path, as_of="2026-11-24") as then:  # A reader before the filing does not see it.
            self.assertEqual(then.source_ids_about(ACME), (REPORT,))

    def test_a_catalog_takes_the_same_change_file_without_the_text(self):
        catalog = LayerWriter(self.directory / "catalog-1.sqlite", name="base", version="2026.11.24", author_id="builder",
                              written="2026-11-25T00:00:00+00:00", keyword_index=False, catalog=True)
        catalog.entity(ACME, "Acme Corp", {"cik": "0000000001"})
        self.document(catalog, REPORT, "Acme Corp 10-K filed 2024-02-01", "Net sales rose.\n\nCosts fell.", "2024-02-01T21:05:00Z", [ACME])
        catalog.seal()
        folder = self.directory / "hosted.sqlite"
        shutil.copy(self.directory / "catalog-1.sqlite", folder)
        change = self.day()  # The file a folder holding the documents takes, text and vectors included.
        with RecordStore(folder) as db:
            db.start_own_layer("fund")
            applied = db.apply_layer_changes(change.path, follows="2026.11.24")
            self.assertEqual((applied.version, applied.records["added"], applied.links["added"]), ("2026.11.25", 2, 2))
            self.assertEqual([(layer.name, layer.version, layer.catalog) for layer in db.layers()],
                             [("fund", "", False), ("base", "2026.11.25", True)])
            text = "Acme and Bolt agreed to merge.".encode()
            self.assertEqual(db.source_fingerprint(LETTER), (sha256(text).hexdigest(), len(text)))
            self.assertEqual([r.id for r in db.sources_about(BOLT).records], [LETTER])
            with patch.dict(os.environ, {"STATED_SERVICE": "0"}), self.assertRaises(KeyError):  # Named, not held: its text is a service's to give.
                db.read_source_text(LETTER)
            counts = [db._db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("source_content", "passages", "passage_vectors", "vector_space")]
            self.assertEqual(counts, [0, 0, 0, 0])
            again = self.day("base-3.sqlite", "2026.11.26", acme="Acme Corporation")  # The same document, sent again.
            self.assertEqual(db.apply_layer_changes(again.path, follows="2026.11.25").records, {"added": 0, "updated": 1, "removed": 0, "kept": 0})
        with RecordStore(self.path) as full:  # The folder that holds the documents takes the text as before.
            full.apply_layer_changes(change.path, follows="2026.11.24")
            self.assertEqual(full.read_source_text(LETTER), text.decode())

    def test_a_file_is_applied_only_to_the_version_it_follows(self):
        change = self.day()
        with RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "follows version 2026.11.23 of base, and this workspace holds 2026.11.24"):
                db.apply_layer_changes(change.path, follows="2026.11.23")
            db.apply_layer_changes(change.path, follows="2026.11.24")
            with self.assertRaisesRegex(ValueError, "this workspace holds 2026.11.25"):  # Not twice.
                db.apply_layer_changes(change.path, follows="2026.11.24")
            self.assertEqual(db.source_ids_about(ACME), (REPORT, LETTER))
        with RecordStore(self.directory / "other.sqlite") as other, self.assertRaisesRegex(ValueError, "no attached layer named 'base'"):
            other.apply_layer_changes(change.path, follows="2026.11.24")

    def test_a_changed_record_is_rewritten_and_the_workspace_told_what_to_reassess(self):
        with RecordStore(self.path) as db, RecordStore(self.path, as_of="2024-06-28") as dated:
            note = dated.create("Finding", text="Acme is a maker of anvils.", author_id="agent")
            dated.create_link(note.id, ACME, "about", author_id="agent")
            applied = db.apply_layer_changes(self.day(acme="Acme Holdings").path, follows="2026.11.24")
            self.assertEqual((applied.records["added"], applied.records["updated"]), (2, 1))
            self.assertEqual(applied.review, {"changed_linked_records": [ACME]})
            self.assertEqual(db.read(ACME).text, "Acme Holdings")
            self.assertEqual([record.id for record in db.search_records("Holdings")], [ACME])  # The record index follows.

    def test_a_file_that_would_replace_a_document_s_text_or_is_altered_changes_nothing(self):
        other = self.writer("other-text.sqlite", "2026.11.25")
        other.entity(ACME, "Acme Corp", {"cik": "0000000001"})
        self.document(other, REPORT, "Acme Corp 10-K filed 2024-02-01", "Net sales fell.", "2024-02-01T21:05:00Z", [ACME])
        self.document(other, NOTICE, "Acme Corp 8-K filed 2026-11-25", "A notice.", "2026-11-25", [ACME])
        altered = self.day()
        with closing(sqlite3.connect(altered.path)) as raw, raw:
            raw.execute("UPDATE layers SET writable = 1")
            raw.execute("UPDATE records SET text = 'Bolt Incorporated' WHERE id = ?", (BOLT,))
            raw.execute("UPDATE layers SET writable = 0")
        with RecordStore(self.path) as db:
            with self.assertRaisesRegex(ValueError, "text differs from the attached copy"):
                db.apply_layer_changes(other.seal().path, follows="2026.11.24")
            with self.assertRaisesRegex(ValueError, "does not match its manifest hash"):
                db.apply_layer_changes(altered.path, follows="2026.11.24")
            self.assertEqual([(layer.name, layer.version, layer.writable) for layer in db.layers()], [("fund", "", True), ("base", "2026.11.24", False)])
            self.assertEqual((db.source_ids_about(ACME), db.read_source_text(REPORT)), ((REPORT,), "Net sales rose.\n\nCosts fell."))
            with self.assertRaises(KeyError):
                db.read(NOTICE)
            with RecordStore(self.path, as_of="2024-06-28") as dated:
                dated.create("Finding", text="Still mine to write.", author_id="agent")


if __name__ == "__main__":
    unittest.main()
