from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from stated._sqlite import sqlite3
from tempfile import TemporaryDirectory
import unittest

from stated import Layer, LayerWriter, RecordStore
from stated.features import derive
from stated.layers import digest


class LayerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        self.db = RecordStore(self.path, layer="base", as_of="2024-06-28")
        self.addCleanup(self.db.close)

    @contextmanager
    def attached(self, name):
        """Writes inside the block land in a new layer that is sealed afterwards, as attaching
        a published layer will fill it."""
        sql = self.db._db
        sql.execute("UPDATE layers SET writable = 0")
        sql.execute("INSERT INTO layers (name, version, writable) VALUES (?, '1', 1)", (name,))
        yield
        sql.execute("UPDATE layers SET writable = 0")
        sql.execute("UPDATE layers SET writable = 1 WHERE name = 'base'")

    def test_new_rows_belong_to_the_named_writable_layer(self):
        self.assertEqual(self.db.layers(), (Layer("base", "", True),))
        finding = self.db.create("Finding", text="Backlog may slip.", author_id="a")
        question = self.db.create("Finding", text="Which customers can defer?", author_id="a")
        link = self.db.create_link(finding.id, question.id, "raises", author_id="a")
        self.assertEqual((finding.layer, self.db.read(finding.id).layer, link.layer), ("base", "base", "base"))
        self.assertEqual(self.db.search_records("backlog")[0].layer, "base")
        self.assertEqual(self.db.list_records().records[0].layer, "base")
        self.assertEqual(self.db.list_links().links[0].layer, "base")
        self.assertEqual(self.db.connections(finding.id).records[question.id].layer, "base")
        self.assertEqual(self.db.connections(finding.id).links[0].layer, "base")
        self.db.close()
        with RecordStore(self.path, layer="ignored-for-existing-databases") as reopened:
            self.assertEqual(reopened.layers(), (Layer("base", "", True),))

    def test_layer_names_must_be_nonblank(self):
        with self.assertRaisesRegex(ValueError, "nonblank"):
            RecordStore(self.path.with_name("blank.sqlite"), layer=" ")

    def test_read_only_layer_refuses_every_edit_but_accepts_links_from_the_workspace(self):
        with self.attached("published"):
            source = self.db.ingest_source(description="Terms", document_text="Deliveries may be rescheduled.",
                                           author_id="a", attributes={"published": "2024-01-02"})
            finding = self.db.create("Finding", text="Backlog may slip.", author_id="a",
                                     citations=[{"source_id": source.id, "quote": "rescheduled"}])
            support = self.db.connections(finding.id).links[0]
        self.assertEqual(self.db.layers(), (Layer("base", "", True), Layer("published", "1", False)))
        self.assertEqual(self.db.read(finding.id).layer, "published")
        for edit in (
            lambda: self.db.update(finding.id, text="Edited", author_id="b"),
            lambda: self.db.patch(finding.id, author_id="b", text="Edited"),
            lambda: self.db.update_link(support.id, from_id=finding.id, to_id=source.id,
                                        relation="qualifies", author_id="b"),
            lambda: self.db.patch_link(support.id, author_id="b", explanation="Edited"),
            lambda: self.db.set_document_context(source.id, title="Terms", summary="", author_id="b"),
        ):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "read-only layer"):
                edit()
        with RecordStore(self.path) as undated:  # A cutoff hides document context.
            self.assertEqual((self.db.read(finding.id).text, self.db.read_link(support.id).explanation,
                              undated.read_document_context(source.id)), ("Backlog may slip.", "Cited evidence.", None))
        # The workspace builds on published records with its own records and links, in both directions.
        challenge = self.db.create("Finding", text="Customers rarely defer.", author_id="b",
                                   citations=[{"source_id": source.id, "quote": "may be"}])
        contradiction = self.db.create_link(challenge.id, finding.id, "contradicts", author_id="b")
        question = self.db.contribute(author_id="b", records=[{"ref": "q", "kind": "Finding", "text": "Who defers?"}],
                                      links=[{"from_id": finding.id, "to_id": "q", "relation": "raises"}])
        self.assertEqual((challenge.layer, contradiction.layer, question.records["q"].layer,
                          question.links[0].layer), ("base", "base", "base", "base"))
        self.assertEqual({link.layer for link in self.db.connections(finding.id).links}, {"base", "published"})
        self.assertEqual({c.record.layer for c in self.db.cited_by(source.id).citations}, {"base", "published"})

    def test_rows_cannot_move_between_layers(self):
        finding = self.db.create("Finding", text="Backlog may slip.", author_id="a")
        self.db._db.execute("INSERT INTO layers (name, version, writable) VALUES ('other', '1', 0)")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "read-only layer"):
            self.db._db.execute("UPDATE records SET layer_key = (SELECT layer_key FROM layers WHERE name = 'other')")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "writable layer"):
            self.db._db.execute(
                """INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)
                   SELECT 'x', kind, text, attributes, author_id, created_by, updated_at, as_of,
                          (SELECT layer_key FROM layers WHERE name = 'other') FROM records""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "layers.writable"):
            self.db._db.execute("UPDATE layers SET writable = 1")
        self.assertEqual(self.db.read(finding.id).layer, "base")



class ExportTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.db = RecordStore(self.directory / "research.sqlite", layer="base", as_of="2024-06-28")
        self.addCleanup(self.db.close)
        self.terms = self.db.ingest_source(description="Terms", document_text="Deliveries may be rescheduled.",
                                           author_id="a", attributes={"publisher": "PowerFrame", "published": "2024-01-02"})
        self.db.chunk_source(self.terms.id)
        with RecordStore(self.directory / "research.sqlite") as undated:  # A cutoff hides document context.
            undated.set_document_context(self.terms.id, title="Delivery terms", summary="Rescheduling.", author_id="a")
        self.call = self.db.ingest_source(description="Call transcript", document_text="We see deferrals ahead.",
                                          author_id="a", attributes={"redistributable": False, "published": "2024-01-02"})
        self.db.chunk_source(self.call.id)
        self.finding = self.db.create("Finding", text="Backlog may slip.", author_id="a",
                                      attributes={"basis": "disclosed"},
                                      citations=[{"source_id": self.terms.id, "quote": "rescheduled"},
                                                 {"source_id": self.call.id, "quote": "deferrals"}])
        self.question = self.db.create("Finding", text="Who defers?", author_id="b")
        self.raises = self.db.create_link(self.finding.id, self.question.id, "raises", author_id="b",
                                          explanation="Open.")

    def test_published_file_holds_the_layer_sealed_with_its_manifest(self):
        path = self.directory / "base-1.sqlite"
        export = self.db.export_layer(path, version="2026.09.30")
        self.assertEqual((export.name, export.version, export.records, export.links, export.sources,
                          export.withheld), ("base", "2026.09.30", 4, 3, 1, 1))
        with RecordStore(path) as published:
            layer, = published.layers()
            self.assertEqual((layer.name, layer.version, layer.writable, layer.content_sha256),
                             ("base", "2026.09.30", False, export.content_sha256))
            self.assertIsNotNone(layer.exported_at)
            # Rows are copied verbatim, IDs, authors and timestamps included.
            self.assertEqual(published.read(self.finding.id), self.finding)
            self.assertEqual(published.read_link(self.raises.id), self.raises)
            self.assertEqual([r.id for r in published.list_records().records],
                             [self.terms.id, self.call.id, self.finding.id, self.question.id])
            self.assertEqual(published.read_source_text(self.terms.id), "Deliveries may be rescheduled.")
            self.assertEqual(published.read_document_context(self.terms.id).title, "Delivery terms")
            self.assertEqual(published.search_records("backlog")[0].id, self.finding.id)
            self.assertEqual([c.record.id for c in published.cited_by(self.terms.id).citations], [self.finding.id])
            # The withheld transcript keeps its record, its hash and length, and the citations into it, but not
            # its text or passages.
            self.assertEqual(published.read(self.call.id).attributes, {"redistributable": False, "published": "2024-01-02"})
            with self.assertRaises(KeyError):
                published.read_source_text(self.call.id)
            self.assertEqual(published._db.execute(
                """SELECT text_sha256 FROM withheld_sources w JOIN records r ON r.record_key = w.source_key
                   WHERE r.id = ?""", (self.call.id,)).fetchone()[0], sha256(b"We see deferrals ahead.").hexdigest())
            self.assertEqual(published.source_fingerprint(self.call.id), (sha256(b"We see deferrals ahead.").hexdigest(), 23))
            cited, = published.cited_by(self.call.id).citations
            self.assertEqual((cited.record.id, cited.start_byte, cited.end_byte), (self.finding.id, 7, 16))
            with self.assertRaises(ValueError):  # A range past the end of the text it does not hold.
                published.cited_by(self.call.id, start_byte=23)
            self.assertEqual(published._db.execute("SELECT count(*) FROM passages").fetchone()[0], 1)
            # Sealed: nothing can be added to a published file.
            with self.assertRaises(sqlite3.IntegrityError), RecordStore(path, as_of="2024-06-28") as dated:
                dated.create("Finding", text="Later", author_id="c")

    def test_export_is_deterministic_and_refuses_to_overwrite(self):
        first = self.db.export_layer(self.directory / "one.sqlite", version="1")
        second = self.db.export_layer(self.directory / "two.sqlite", version="2")
        self.assertEqual(first.content_sha256, second.content_sha256)
        self.db.patch(self.question.id, author_id="b", attributes={"status": "open"})
        third = self.db.export_layer(self.directory / "three.sqlite", version="3")
        self.assertNotEqual(first.content_sha256, third.content_sha256)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.db.export_layer(self.directory / "one.sqlite", version="4")
        with self.assertRaisesRegex(ValueError, "nonblank"):
            self.db.export_layer(self.directory / "four.sqlite", version=" ")

    def test_only_the_workspace_layer_is_exported_and_cross_layer_links_are_refused(self):
        sql = self.db._db
        sql.execute("UPDATE layers SET writable = 0")
        sql.execute("INSERT INTO layers (name, version, writable) VALUES ('attached', '1', 1)")
        published = self.db.create("Finding", text="Published elsewhere.", author_id="p")
        sql.execute("UPDATE layers SET writable = 0")
        sql.execute("UPDATE layers SET writable = 1 WHERE name = 'base'")
        export = self.db.export_layer(self.directory / "own.sqlite", version="1")
        self.assertEqual(export.records, 4)
        with RecordStore(self.directory / "own.sqlite") as file:
            with self.assertRaises(KeyError):
                file.read(published.id)
        self.db.create_link(self.finding.id, published.id, "corroborates", author_id="a")
        with self.assertRaisesRegex(ValueError, "1 links reach records in other layers"):
            self.db.export_layer(self.directory / "crossing.sqlite", version="2")


class LayerFeatureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.release = self.folder / "map.sqlite"
        self.path = self.folder / "builder.sqlite"
        self.publisher = self.enterContext(RecordStore(self.path, layer="map"))
        self.reader = self.enterContext(RecordStore(self.folder / "reader.sqlite"))
        self.subject = self.publisher.create("Entity", text="Company", author_id="setup").id
        self.share = self.publisher.define_feature(author_id="r", key="share", type="number", min=0, max=1,
                                                   instructions="Market share.", units="fraction")
        self.publisher.schedule_feature("share", every="week", start="2024-04-01")
        self.publisher.define_feature(author_id="r", key="private", type="boolean", instructions="Unpublished.")
        with RecordStore(self.path, as_of="2024-04-01") as dated:
            self.value = dated.contribute(author_id="agent", records=[{
                "ref": "v", "kind": "Variable", "text": "Market share", "attributes": {
                    "key": "share", "feature": self.share.id, "value": 0.4}}],
                links=[{"from_id": "v", "to_id": self.subject, "relation": "about"}]).records["v"]

    def test_published_value_keeps_the_definition_it_names(self):
        self.publisher.export_layer(self.release, version="1")
        with RecordStore(self.release, read_only=True) as sealed:
            self.assertEqual(sealed.read(self.value.id).attributes["feature"], self.share.id)
            self.assertEqual(sealed.read_feature(self.share.id), self.publisher.read_feature("share"))
        self.reader.attach_layer(self.release)
        self.assertEqual(self.reader.list_features(), (self.publisher.read_feature("share"),))
        table = self.reader.feature_table(["share"], start="2024-04-01", end="2024-04-01")
        self.assertEqual(table.rows[0][3], 0.4)
        self.reader.attach_layer(self.release)
        with self.assertRaisesRegex(ValueError, "fixed"):
            self.reader.update_feature(self.share.id, author_id="editor", instructions="Other.", type="number")

    def test_sets_and_formulas_match_in_full_and_change_files(self):
        self.publisher.export_layer(self.release, version="1")
        self.reader.attach_layer(self.release)
        mix = self.publisher.define_feature(author_id="r", key="mix", type="number", min=0, max=1,
                                            categories=["food", "other"], instructions="Shares of revenue.")
        self.publisher.define_feature(author_id="r", key="percent", type="number", formula="share * 100",
                                      instructions="Market share in percent.")
        with RecordStore(self.path, as_of="2024-04-02") as dated:
            dated.contribute(author_id="agent", records=[
                {"ref": "line", "kind": "Variable", "text": "Food", "attributes": {
                    "key": "mix:food", "set": mix.id, "kind": "mix", "member": "food", "value": 0.5}},
                {"ref": "head", "kind": "Variable", "text": "Mix", "attributes": {
                    "key": "mix", "feature": mix.id, "value": 0.5}}],
                links=[{"from_id": ref, "to_id": self.subject, "relation": "about"} for ref in ("line", "head")])
            derive(dated, self.subject, author_id="formula")
        second = self.folder / "second.sqlite"
        release = self.publisher.export_layer(second, version="2")
        with closing(sqlite3.connect(second)) as published:
            self.assertEqual(digest(published, 1), release.content_sha256)
        self.reader.apply_layer_changes(second, follows="1")
        with RecordStore(self.folder / "fresh.sqlite") as fresh:
            fresh.attach_layer(second)
            self.assertEqual(fresh.list_features(), self.reader.list_features())
            for target in (self.reader, fresh):
                self.assertEqual(target.read_feature("mix").categories, ("food", "other"))
                self.assertEqual(target.relationships(self.subject)[0].value, 0.5)
                self.assertEqual(target.read_feature("percent").formula, "share * 100")
                self.assertEqual(target.feature_values("percent").values[0]["value"], 40)

    def test_member_without_a_head_still_names_a_fixed_definition(self):
        named = self.publisher.define_feature(author_id="r", key="buyers", type="count", instructions="Buyers.")
        buyer = self.publisher.create("Entity", text="Buyer", author_id="setup").id
        with RecordStore(self.path, as_of="2024-04-02") as dated:
            dated.contribute(author_id="agent", records=[{
                "ref": "member", "kind": "Variable", "text": "Buyer", "attributes": {
                    "key": f"customer:{buyer}", "set": named.id, "kind": "customer", "value": None}}],
                links=[{"from_id": "member", "to_id": self.subject, "relation": "about"},
                       {"from_id": "member", "to_id": buyer, "relation": "with"}])
        self.publisher.export_layer(self.release, version="1")
        self.reader.attach_layer(self.release)
        with self.assertRaisesRegex(ValueError, "fixed"):
            self.reader.update_feature(named.id, author_id="r", instructions="Other.", type="count")

    def test_replacements_include_predecessors_without_values_and_keep_personal_work(self):
        self.publisher.export_layer(self.release, version="1")
        self.reader.attach_layer(self.release)
        mine = self.reader.define_feature(key="own", type="date", author_id="reader", instructions="Date.")
        prior = self.publisher.define_feature(author_id="r", key="share", type="number",
                                              instructions="Prior.", replaces=self.share.id)
        current = self.publisher.define_feature(author_id="r", key="share", type="number",
                                                instructions="Current.", replaces=prior.id)
        with RecordStore(self.path, as_of="2024-04-02") as dated:
            dated.contribute(author_id="agent", records=[{
                "ref": "v", "kind": "Variable", "text": "Revised share", "attributes": {
                    "key": "share", "feature": current.id, "value": 0.6}}],
                links=[{"from_id": "v", "to_id": self.subject, "relation": "about"}])
        second = self.folder / "second.sqlite"
        self.publisher.export_layer(second, version="2")
        self.reader.attach_layer(second)
        self.assertEqual(self.reader.read_feature("share").id, current.id)
        self.assertEqual(self.reader.read_feature(prior.id).replaces, self.share.id)
        self.assertEqual(self.reader.read_feature("own"), mine)

    def test_conflicting_keys_and_ids_abort_attachment(self):
        self.publisher.export_layer(self.release, version="1")
        local = self.reader.define_feature(key="share", type="number", instructions="Different.", author_id="reader")
        with self.assertRaisesRegex(ValueError, "conflicting feature key"):
            self.reader.attach_layer(self.release)
        self.assertEqual(self.reader.list_features(), (local,))
        self.reader._db.execute("UPDATE features SET id = ?", (self.share.id,))
        with self.assertRaisesRegex(ValueError, "conflicting feature definition"):
            self.reader.attach_layer(self.release)
        self.assertEqual(len(self.reader.layers()), 1)
        self.assertEqual(self.reader.list_records().records, ())

    def test_corrupt_instructions_or_missing_definition_abort_full_and_change_files(self):
        self.publisher.export_layer(self.release, version="1")
        self.reader.attach_layer(self.release)
        second = self.folder / "second.sqlite"
        self.publisher.export_layer(second, version="2")
        before = self.reader.layers()
        for statement, message in (("UPDATE features SET instructions = 'Tampered'", "manifest hash"),
                                   ("DELETE FROM features", "missing feature definition")):
            with closing(sqlite3.connect(second)) as altered, altered:
                altered.execute(statement)
            with self.assertRaisesRegex(ValueError, message):
                self.reader.attach_layer(second)
            with self.assertRaisesRegex(ValueError, message):
                self.reader.apply_layer_changes(second, follows="1")
            self.assertEqual(self.reader.layers(), before)
            self.assertEqual(self.reader.read_feature("share"), self.publisher.read_feature("share"))


class MapDependencyTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.folder / "base.sqlite"
        self.release = self.folder / "map.sqlite"
        self.subject = "778a8708-5c98-4e79-8066-d55a58576d0d"
        self.filing = "f575da3b-7258-4705-943b-979c1a05725e"
        self.documents(self.base)
        self.publisher = self.enterContext(RecordStore(self.folder / "builder.sqlite", layer="map"))
        self.publisher.attach_layer(self.base)
        definition = self.publisher.define_feature(key="sales", type="number", instructions="Revenue.", author_id="r")
        with RecordStore(self.folder / "builder.sqlite", as_of="2024-04-02") as dated:
            self.value = dated.contribute(author_id="agent", records=[{
                "ref": "sale", "kind": "Variable", "text": "Sales", "attributes": {
                    "key": "sales", "feature": definition.id, "value": 50},
                "citations": [{"source_id": self.filing, "quote": "$50"}]}],
                links=[{"from_id": "sale", "to_id": self.subject, "relation": "about"}]).records["sale"]
        self.reader = self.enterContext(RecordStore(self.folder / "reader.sqlite"))
        self.reader.create("Entity", text="Personal", author_id="user")

    def documents(self, path, *, catalog=False, cik="0000123456", document="report.htm", text="Revenue was $50."):
        writer = LayerWriter(path, name="base", author_id="loader", catalog=catalog, version="2" if catalog else "1")
        writer.entity(self.subject, "Company", {"cik": cik})
        writer.source(self.filing, "Report", text, about=[self.subject], attributes={
            "published": "2024-04-01T12:00:00Z", "document": document, "accession": "acme-001"})
        writer.seal()

    def test_map_links_and_citations_resolve_by_stable_id_over_a_different_base_key(self):
        released = self.publisher.export_layer(self.release, version="1", base_layer="base")
        self.assertEqual((released.records, released.sources), (1, 0))
        with closing(sqlite3.connect(self.release)) as raw:
            self.assertEqual(digest(raw, 1), released.content_sha256)
            self.assertEqual(raw.execute("SELECT count(*) FROM source_content").fetchone()[0], 0)
        self.assertNotIn(b"Revenue was $50.", self.release.read_bytes())
        with self.assertRaisesRegex(ValueError, "attach-layer"):
            RecordStore(self.release)
        self.reader.attach_layer(self.base)
        self.reader.attach_layer(self.release)
        before = self.reader.layers()
        self.assertEqual(self.reader.attach_layer(self.release).records["added"], 0)
        self.assertEqual(self.reader.layers(), before)
        self.assertEqual(len(self.reader.layers()), 3)
        self.assertEqual(self.reader.read(self.value.id).layer, "map")
        self.assertEqual(self.reader.read(self.subject).layer, "base")
        self.assertEqual(self.reader.cited_by(self.filing).citations[0].record.id, self.value.id)
        self.assertEqual(self.reader.feature_values("sales", entity_id=self.subject).values[0]["value"], 50)
        citation = self.reader.read(self.value.id).attributes["citations"][0]
        self.assertEqual(self.reader.read_source_text(self.filing, start_byte=citation["start_byte"],
                                                     end_byte=citation["end_byte"]), "$50")

    def test_requires_the_declared_base_and_refuses_a_missing_dependency_atomically(self):
        with self.assertRaisesRegex(ValueError, "--base-layer"):
            self.publisher.export_layer(self.release, version="1")
        with self.assertRaisesRegex(ValueError, "missing reference"):
            self.publisher.export_layer(self.release, version="1", base_layer="different")
        self.publisher.export_layer(self.release, version="1", base_layer="base")
        with self.assertRaisesRegex(ValueError, "missing reference"):
            self.reader.attach_layer(self.release)
        self.assertEqual(len(self.reader.layers()), 1)
        self.assertEqual(self.reader.list_features(), ())

    def test_wrong_issuer_document_or_text_for_the_same_id_is_not_the_base(self):
        self.publisher.export_layer(self.release, version="1", base_layer="base")
        for index, change in enumerate(({"cik": "0000000001"}, {"document": "other.htm"}, {"text": "Revenue was $60."})):
            with self.subTest(change=change):
                different = self.folder / f"base{index}.sqlite"
                self.documents(different, catalog=True, **change)
                with RecordStore(self.folder / f"reader{index}.sqlite") as reader:
                    reader.attach_layer(different)
                    with self.assertRaisesRegex(ValueError, "differs from the installed base"):
                        reader.attach_layer(self.release)
                    self.assertEqual(len(reader.layers()), 2)
                    self.assertEqual(reader.list_features(), ())

    def test_newer_catalog_supports_a_formula_and_dated_versions_without_text_downloads(self):
        catalog = self.folder / "catalog.sqlite"
        self.documents(catalog, catalog=True)
        self.reader.attach_layer(catalog)
        self.publisher.export_layer(self.release, version="1", base_layer="base")
        self.reader.attach_layer(self.release)
        self.publisher.define_feature(key="double", author_id="r", type="number", instructions="Twice.", formula="sales * 2")
        with RecordStore(self.folder / "builder.sqlite", as_of="2024-04-03") as dated:
            changed = dated.patch(self.value.id, author_id="agent", attributes={"value": 55})
            derive(dated, self.subject, author_id="formula")
        update = self.folder / "update.sqlite"
        self.publisher.export_layer(update, version="2", base_layer="base")
        self.reader.apply_layer_changes(update, follows="1")
        self.assertEqual(self.reader.feature_values("double").values[0]["value"], 110)
        self.assertIn(self.value.id, self.reader.connections(changed.id).records)
        self.assertEqual(self.reader.cited_by(self.filing).citations[0].record.id, self.value.id)
        with RecordStore(self.folder / "reader.sqlite", as_of="2024-04-02", read_only=True) as earlier:
            self.assertEqual(earlier.feature_values("sales").values[0]["value"], 50)
            self.assertEqual(len(earlier.feature_values("double").values), 0)

    def test_damaged_reference_fails_both_paths_before_any_change(self):
        self.reader.attach_layer(self.base)
        self.publisher.export_layer(self.release, version="1", base_layer="base")
        self.reader.attach_layer(self.release)
        before = self.reader.layers()
        update = self.folder / "update.sqlite"
        self.publisher.export_layer(update, version="2", base_layer="base")
        with closing(sqlite3.connect(update)) as raw, raw:
            raw.execute("UPDATE layers SET writable = 1 WHERE name = 'base'")
            raw.execute("UPDATE records SET attributes = '{}' WHERE id = ?", (self.filing,))
            raw.execute("UPDATE layers SET writable = 0")
        with self.assertRaisesRegex(ValueError, "manifest hash"):
            self.reader.attach_layer(update)
        with self.assertRaisesRegex(ValueError, "manifest hash"):
            self.reader.apply_layer_changes(update, follows="1")
        self.assertEqual(self.reader.layers(), before)


class AttachTests(unittest.TestCase):
    """A publisher's workspace exports versions; a subscriber's workspace attaches them and builds on them."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.publisher = RecordStore(self.directory / "publisher.sqlite", layer="base", as_of="2024-06-28")
        self.addCleanup(self.publisher.close)
        self.terms = self.publisher.ingest_source(description="Terms", document_text="Deliveries may be rescheduled.",
                                                  author_id="p", attributes={"published": "2024-01-02"})
        self.publisher.chunk_source(self.terms.id)
        with RecordStore(self.directory / "publisher.sqlite") as undated:  # A cutoff hides document context.
            undated.set_document_context(self.terms.id, title="Delivery terms", summary="", author_id="p")
        self.finding = self.publisher.create("Finding", text="Backlog may slip.", author_id="p",
                                             citations=[{"source_id": self.terms.id, "quote": "rescheduled"}])
        self.dropped = self.publisher.create("Finding", text="Dropped later.", author_id="p")
        self.orphan = self.publisher.create("Finding", text="Dropped later, unlinked.", author_id="p")
        self.raises = self.publisher.create_link(self.finding.id, self.dropped.id, "raises", author_id="p")
        self.v1 = self.directory / "base-1.sqlite"
        self.publisher.export_layer(self.v1, version="1")
        self.subscriber = RecordStore(self.directory / "fund.sqlite", layer="fund", as_of="2024-06-28")
        self.addCleanup(self.subscriber.close)

    def test_attach_copies_the_layer_read_only_and_the_workspace_builds_on_it(self):
        attachment = self.subscriber.attach_layer(self.v1)
        self.assertEqual((attachment.name, attachment.version, attachment.records, attachment.links, attachment.review),
                         ("base", "1", {"added": 4, "updated": 0, "removed": 0, "kept": 0},
                          {"added": 2, "updated": 0, "removed": 0}, {}))
        own, base = self.subscriber.layers()
        self.assertEqual((own.name, own.writable, base.name, base.version, base.writable), ("fund", True, "base", "1", False))
        self.assertEqual(base.content_sha256, attachment.content_sha256)
        self.assertEqual(self.subscriber.read(self.finding.id), self.finding)
        self.assertEqual(self.subscriber.read_link(self.raises.id), self.raises)
        self.assertEqual(self.subscriber.read_source_text(self.terms.id), "Deliveries may be rescheduled.")
        with RecordStore(self.directory / "fund.sqlite") as undated:  # A cutoff hides document context.
            self.assertEqual(undated.read_document_context(self.terms.id).title, "Delivery terms")
        self.assertEqual([c.record.id for c in self.subscriber.cited_by(self.terms.id).citations], [self.finding.id])
        self.assertEqual(self.subscriber.search_records("backlog")[0].layer, "base")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "read-only layer"):
            self.subscriber.patch(self.finding.id, author_id="f", text="Edited")
        challenge = self.subscriber.create("Finding", text="Customers rarely defer.", author_id="f",
                                           citations=[{"source_id": self.terms.id, "quote": "may be"}])
        link = self.subscriber.create_link(challenge.id, self.finding.id, "contradicts", author_id="f")
        self.assertEqual((challenge.layer, link.layer), ("fund", "fund"))
        # Attaching the same version again changes nothing.
        again = self.subscriber.attach_layer(self.v1)
        self.assertEqual((again.records, again.links), ({"added": 0, "updated": 0, "removed": 0, "kept": 0},
                                                        {"added": 0, "updated": 0, "removed": 0}))

    def test_a_new_version_updates_in_place_and_reports_what_to_review(self):
        self.subscriber.attach_layer(self.v1)
        challenge = self.subscriber.create("Finding", text="Customers rarely defer.", author_id="f",
                                           citations=[{"source_id": self.terms.id, "quote": "may be"}])
        self.subscriber.create_link(challenge.id, self.finding.id, "contradicts", author_id="f")
        self.subscriber.create_link(challenge.id, self.dropped.id, "partly_answers", author_id="f")
        key_before = self.subscriber._record_key(self.finding.id)
        # Version 2: the finding is revised, one question is added, two are dropped, the raises link changes.
        self.publisher.patch(self.finding.id, author_id="p", text="Backlog may slip a quarter.")
        added = self.publisher.create("Finding", text="Added in version 2.", author_id="p")
        self.publisher.patch_link(self.raises.id, author_id="p", to_id=added.id)
        sql = self.publisher._db
        for record in (self.dropped, self.orphan):
            sql.execute("DELETE FROM records WHERE id = ?", (record.id,))
        v2 = self.directory / "base-2.sqlite"
        self.publisher.export_layer(v2, version="2")

        attachment = self.subscriber.attach_layer(v2)
        self.assertEqual(attachment.records, {"added": 1, "updated": 1, "removed": 1, "kept": 1})
        self.assertEqual(attachment.links, {"added": 0, "updated": 1, "removed": 0})
        self.assertEqual(attachment.review, {"changed_linked_records": [self.finding.id],
                                             "removed_upstream_but_linked": [self.dropped.id]})
        self.assertEqual(self.subscriber.layers()[1].version, "2")
        self.assertEqual(self.subscriber.read(self.finding.id).text, "Backlog may slip a quarter.")
        self.assertEqual(self.subscriber._record_key(self.finding.id), key_before)  # Keys survive versions.
        self.assertEqual(self.subscriber.read_link(self.raises.id).to_id, added.id)
        self.assertEqual(self.subscriber.read(self.dropped.id).layer, "base")
        with self.assertRaises(KeyError):
            self.subscriber.read(self.orphan.id)
        self.assertEqual({c.record.id for c in self.subscriber.cited_by(self.terms.id).citations},
                         {self.finding.id, challenge.id})
        self.assertEqual(self.subscriber.search_records("quarter")[0].id, self.finding.id)
        # Version 3 retires the finding; the review separates retirements from edits.
        replacement = self.publisher.create("Finding", text="Backlog will not slip.", author_id="p")
        self.publisher.create_link(replacement.id, self.finding.id, "supersedes", author_id="p")
        self.publisher.patch(self.finding.id, author_id="p", attributes={"status": "superseded"})
        v3 = self.directory / "base-3.sqlite"
        self.publisher.export_layer(v3, version="3")
        attachment = self.subscriber.attach_layer(v3)
        self.assertEqual(attachment.review, {"retired_linked_records": [self.finding.id],
                                             "removed_upstream_but_linked": [self.dropped.id]})

    def test_withdrawn_text_leaves_and_changed_text_is_refused(self):
        self.subscriber.attach_layer(self.v1)
        cite = self.subscriber.create("Finding", text="Cites terms.", author_id="f",
                                      citations=[{"source_id": self.terms.id, "quote": "may be"}])
        self.publisher.patch(self.terms.id, author_id="p", attributes={"redistributable": False})
        v2 = self.directory / "base-2.sqlite"
        self.publisher.export_layer(v2, version="2")
        self.subscriber.attach_layer(v2)
        for read in (self.subscriber.read_source_text, self.subscriber.read_document_context):
            with self.assertRaises(KeyError):  # No text, so nothing derived from it either.
                read(self.terms.id)
        self.assertEqual(self.subscriber.read(cite.id).attributes["citations"][0]["source_id"], self.terms.id)
        # The citation is of the Source, not of the copy of its text, so it is still found from the Source.
        self.assertIn(cite.id, [c.record.id for c in self.subscriber.cited_by(self.terms.id).citations])
        self.assertEqual(self.subscriber._db.execute("SELECT count(*) FROM passages").fetchone()[0], 0)
        # A different text under the same Source ID can never replace the fixed copy.
        other = RecordStore(self.directory / "other.sqlite", layer="base")
        self.addCleanup(other.close)
        other._db.execute("INSERT INTO records (id, kind, text, attributes, author_id, created_by, updated_at, as_of, layer_key)"
                          " VALUES (?, 'Source', 'Terms', '{}', 'p', 'p', 'now', '2026-01-01', 1)", (self.terms.id,))
        other._db.execute("INSERT INTO source_content (source_key, text_utf8, text_sha256) VALUES (1, ?, ?)",
                          (b"Different.", sha256(b"Different.").hexdigest()))
        v3 = self.directory / "base-3.sqlite"
        other.export_layer(v3, version="3")
        fresh = RecordStore(self.directory / "fresh.sqlite")
        self.addCleanup(fresh.close)
        fresh.attach_layer(self.v1)
        with self.assertRaisesRegex(ValueError, "text differs"):
            fresh.attach_layer(v3)
        self.assertEqual(fresh.layers()[1].version, "1")  # Nothing changed.

    def test_attach_refuses_bad_files_and_the_workspace_own_layer(self):
        with self.assertRaisesRegex(ValueError, "not a file"):
            self.subscriber.attach_layer(self.directory / "missing.sqlite")
        with self.assertRaisesRegex(ValueError, "exactly one sealed layer"):
            self.subscriber.attach_layer(self.directory / "publisher.sqlite")
        with self.assertRaisesRegex(ValueError, "own layer"):
            self.publisher.attach_layer(self.v1)
        altered = self.directory / "altered.sqlite"
        altered.write_bytes(self.v1.read_bytes())
        with RecordStore(altered, as_of="2024-06-28") as file:
            file._db.execute("UPDATE layers SET writable = 1")
            file.patch(self.orphan.id, author_id="x", text="tampered")
            file._db.execute("UPDATE layers SET writable = 0")
        with self.assertRaisesRegex(ValueError, "manifest hash"):
            self.subscriber.attach_layer(altered)
        self.assertEqual(len(self.subscriber.layers()), 1)
