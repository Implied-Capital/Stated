from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from stated._sqlite import sqlite3
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore


class PointInTimeTests(unittest.TestCase):
    """Reads at a cutoff see what a reader on that date could have; writes are stamped with it."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        self.live = RecordStore(self.path)  # Today, outside any cutoff.
        self.addCleanup(self.live.close)
        self.today = datetime.now(UTC).date().isoformat()
        self.bank = self.live.create("Entity", text="Silicon Valley Bank", author_id="setup")
        self.annual = self.live.ingest_source(
            description="2022 annual report", document_text="Deposits were $173.1 billion at year end.",
            author_id="setup", attributes={"published": "2023-02-24"})
        self.undated = self.live.ingest_source(description="A page", document_text="Deposits fell further.",
                                               author_id="setup")
        self.later = self.live.ingest_source(description="A release", document_text="The bank was closed.",
                                             author_id="setup", attributes={"published": "2023-03-10"})
        for source in (self.annual, self.undated, self.later):
            self.live.chunk_source(source.id)

    def at(self, date):
        store = RecordStore(self.path, as_of=date)
        self.addCleanup(store.close)
        return store

    def test_seen_from_gives_the_date_each_record_is_first_seen(self):
        disclosed = self.at("2023-03-01").create("Finding", text="Deposits were $173.1 billion.", author_id="agent",
                                                 attributes={"basis": "disclosed"})
        self.at("2023-03-01").create_link(disclosed.id, self.annual.id, "supported_by", author_id="agent")
        inferred = self.at("2023-03-01").create("Finding", text="Deposits were falling.", author_id="agent",
                                                attributes={"basis": "inference"})
        self.assertEqual(self.live.seen_from([self.annual.id, self.undated.id, self.bank.id, disclosed.id, inferred.id,
                                              "missing"]),
                         {self.annual.id: "2023-02-24", self.undated.id: None, self.bank.id: "",
                          disclosed.id: "2023-03-01", inferred.id: "2023-03-01"})

    def test_writes_are_stamped_with_the_cutoff_or_the_date(self):
        self.assertEqual(self.bank.as_of, self.today)
        cutoff = self.at("2023-02-24")
        finding = cutoff.create("Finding", text="Deposits were falling.", author_id="agent",
                                attributes={"basis": "inference"})
        link = cutoff.create_link(finding.id, self.bank.id, "about", author_id="agent")
        self.assertEqual((finding.as_of, link.as_of), ("2023-02-24", "2023-02-24"))
        # An edit at the same cutoff keeps the stamp; a live edit of a live record restamps it to the day.
        self.assertEqual(cutoff.patch(finding.id, author_id="agent", attributes={"topic": "deposits"}).as_of,
                         "2023-02-24")
        self.assertEqual(cutoff.patch_link(link.id, author_id="agent", explanation="Subject.").as_of, "2023-02-24")
        self.assertEqual(self.live.patch(self.annual.id, author_id="agent", text="Annual report").as_of, self.today)

    def test_rows_are_edited_only_at_the_cutoff_they_were_written_at(self):
        then = self.at("2023-02-24")
        finding = then.create("Finding", text="Then.", author_id="agent", attributes={"basis": "inference"})
        link = then.create_link(finding.id, self.bank.id, "about", author_id="agent")
        company = then.create("Entity", text="A counterparty", author_id="agent")
        other = then.create("Finding", text="Then, again.", author_id="agent", attributes={"basis": "inference"})
        march = self.at("2023-03-01")
        with self.assertRaisesRegex(ValueError, "written as of 2023-02-24 and cannot be edited as of 2023-03-01"):
            march.patch(finding.id, author_id="agent", attributes={"status": "superseded"})
        with self.assertRaisesRegex(ValueError, "cannot be edited"):
            march.update(finding.id, text="Rewritten", author_id="agent")
        with self.assertRaisesRegex(ValueError, "cannot be edited"):
            march.merge(other.id, finding.id, author_id="agent")
        for store in (self.live, march):
            with self.assertRaisesRegex(ValueError, "cannot be edited"):
                store.patch_link(link.id, author_id="agent", explanation="Changed")
            with self.assertRaisesRegex(ValueError, "cannot be edited"):
                store.update_link(link.id, from_id=finding.id, to_id=self.bank.id, relation="about", author_id="agent")
        # The other way round is refused the same way: what a loader wrote is not edited at a cutoff.
        with self.assertRaisesRegex(ValueError, "written without a cutoff and cannot be edited as of 2023-03-01"):
            march.patch(self.annual.id, author_id="agent", text="Changed")
        # An Entity is no exception: a run's is edited at its cutoff, a loader's without one.
        with self.assertRaisesRegex(ValueError, "written as of 2023-02-24 and cannot be edited without a cutoff"):
            self.live.patch(company.id, author_id="agent", attributes={"aliases": ["ACME"]})
        with self.assertRaisesRegex(ValueError, "written without a cutoff and cannot be edited as of 2023-03-01"):
            march.patch(self.bank.id, author_id="agent", attributes={"aliases": ["SVB"]})
        self.assertEqual(then.patch(company.id, author_id="agent", attributes={"aliases": ["ACME"]}).as_of, "2023-02-24")
        self.assertEqual(self.live.patch(self.bank.id, author_id="agent", attributes={"aliases": ["SVB"]}).as_of, self.today)
        self.assertEqual(self.live.seen_from([self.bank.id, company.id]), {self.bank.id: "", company.id: "2023-02-24"})
        self.assertEqual(self.live.read(finding.id).text, "Then.")

    def test_findings_models_variables_and_their_links_need_a_cutoff(self):
        then = self.at("2023-02-24")
        finding = then.create("Finding", text="Then.", author_id="agent", attributes={"basis": "inference"})
        for kind in ("Finding", "Model", "Variable"):
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(ValueError, f"a {kind} and its links are written only at a cutoff"):
                    self.live.create(kind, text="Live.", author_id="agent")
        refused = (
            lambda: self.live.contribute(author_id="agent", records=[{"ref": "e", "kind": "Entity", "text": "A lender"},
                                                                     {"ref": "f", "kind": "Finding", "text": "Live."}]),
            lambda: self.live.create_link(finding.id, self.bank.id, "about", author_id="agent"),
            lambda: self.live.patch(finding.id, author_id="agent", text="Changed"),
            lambda: self.live.update(finding.id, text="Rewritten", author_id="agent"),
            lambda: self.live.merge(finding.id, then.create("Finding", text="Then, twice.", author_id="agent").id,
                                    author_id="agent"))
        for write in refused:
            with self.assertRaisesRegex(ValueError, "written only at a cutoff"):
                write()
        self.assertEqual(self.live.read(finding.id), finding)
        self.assertEqual(self.live.list_records(kind="Entity").records, (self.bank,))  # The batch wrote nothing.
        # What a loader brings needs no cutoff: Entities, Sources and the links between them.
        self.assertEqual(self.live.create_link(self.annual.id, self.bank.id, "about", author_id="setup").as_of, self.today)

    def test_sources_at_a_cutoff_need_a_publication_date_by_then(self):
        then = self.at("2023-02-24")
        for attributes in (None, {"published": "2023-03-10"}, {"published": "March 2023"}, {"published": 2023}):
            with self.subTest(attributes=attributes):
                with self.assertRaisesRegex(ValueError, "needs attributes.published, a date on or before the cutoff"):
                    then.ingest_source(description="Late", document_text="Late.", author_id="agent", attributes=attributes)
                with self.assertRaisesRegex(ValueError, "needs attributes.published"):
                    then.create("Source", text="Late", author_id="agent", attributes=attributes)
        source = then.ingest_source(description="In time", document_text="In time.", author_id="agent",
                                    attributes={"published": "2023-02-24T09:00:00"})
        self.assertEqual(then.read(source.id).as_of, "2023-02-24")
        with self.assertRaisesRegex(ValueError, "needs attributes.published"):
            then.patch(source.id, author_id="agent", attributes={"published": "2023-02-25"})
        self.assertEqual(self.live.list_records(kind="Source").records[-1].id, source.id)

    def test_document_summaries_are_hidden_at_a_cutoff(self):
        self.live.set_document_context(self.annual.id, title="2022 annual report", summary="Filed weeks before the end.",
                                       author_id="model")
        self.assertIsNotNone(self.live.read_document_context(self.annual.id))
        then = self.at("2023-02-24")
        self.assertIsNone(then.read_document_context(self.annual.id))
        self.assertEqual([s.document_context for s in then.search_documents("deposits")], [None])

    def test_sources_are_seen_from_their_publication_date(self):
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-23"):
            self.at("2023-02-23").read(self.annual.id)
        self.assertEqual(self.at("2023-02-24").read(self.annual.id), self.annual)
        for store in (self.at("2023-02-24"), self.at(self.today)):  # No date, never seen.
            with self.assertRaises(KeyError):
                store.read(self.undated.id)
            with self.assertRaises(KeyError):
                store.read_source_text(self.undated.id)
        day = self.at("2023-03-01")
        with self.assertRaises(KeyError):
            day.locate_source_text(self.later.id, "closed")
        self.assertEqual({r.id for r in day.search_records("report release")}, {self.annual.id})
        self.assertEqual({r.id for r in day.list_records(kind="Source").records}, {self.annual.id})
        self.assertEqual({s.source_id for s in day.search_documents("deposits")}, {self.annual.id})
        with self.assertRaisesRegex(KeyError, "not visible"):
            day.resolve_id(self.later.id[:8])
        self.assertEqual(len(self.live.list_records(kind="Source").records), 3)

    def test_findings_are_seen_from_the_cutoff_they_were_written_at(self):
        cite = lambda *sources: [{"source_id": s.id, "quote": "Deposits"} for s in sources]
        march = self.at("2023-03-01")  # Written in March, each citing the February report.
        disclosed = march.create("Finding", text="Deposits were $173.1 billion.", author_id="agent",
                                 attributes={"basis": "disclosed"}, citations=cite(self.annual))
        inference = march.create("Finding", text="Deposits looked fragile.", author_id="agent",
                                 attributes={"basis": "inference"}, citations=cite(self.annual))
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-03-01"):  # No cutoff sees an undated Source.
            march.create("Finding", text="Deposits fell.", author_id="agent", attributes={"basis": "disclosed"},
                         citations=cite(self.annual, self.undated))
        # The report was public in February, but which of its figures to record was chosen in March: a reader
        # between the two sees the report and neither Finding, disclosed or not.
        day = self.at("2023-02-28")
        self.assertEqual(day.read(self.annual.id).id, self.annual.id)
        self.assertEqual(day.list_records(kind="Finding").records, ())
        self.assertEqual(day.cited_by(self.annual.id).citations, ())
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-28"):
            day.read(disclosed.id)
        self.assertEqual({r.id for r in march.list_records(kind="Finding").records}, {disclosed.id, inference.id})
        self.assertEqual([c.record.id for c in march.cited_by(self.annual.id).citations], [disclosed.id, inference.id])

    def test_an_entity_a_run_creates_is_seen_from_its_cutoff(self):
        march = self.at("2023-03-01")
        buyer = march.create("Entity", text="First Citizens, which bought the bank", author_id="agent")
        march.create_link(self.annual.id, buyer.id, "about", author_id="agent")
        self.assertEqual(self.live.seen_from([self.bank.id, buyer.id]), {self.bank.id: "", buyer.id: "2023-03-01"})
        day = self.at("2023-02-24")  # A reader before the run sees the loader's Entity and not the run's.
        self.assertEqual([r.id for r in day.list_records(kind="Entity").records], [self.bank.id])
        self.assertEqual(len(day.search_records("First Citizens")), 0)
        for hidden in (lambda: day.read(buyer.id),
                       lambda: day.create_link(self.annual.id, buyer.id, "about", author_id="agent")):
            with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
                hidden()
        self.assertEqual({r.id for r in march.list_records(kind="Entity").records}, {self.bank.id, buyer.id})
        self.assertEqual(self.at("2023-03-13").read(buyer.id), buyer)

    def test_a_fetched_page_is_seen_from_the_day_it_was_fetched(self):
        fetched = "2023-03-05T09:30:00+00:00"
        page = lambda name, **attributes: self.live.ingest_source(
            description=name, document_text=f"{name}: deposits fell.", author_id="setup",
            attributes={"url": f"https://example.com/{name}"} | attributes).id
        backdated = page("backdated", published="2023-02-01", retrieved_at=fetched)  # Given a date before the fetch.
        undated = page("undated", retrieved_at=fetched)
        after = page("after", published="2023-03-08", retrieved_at=fetched)
        unread = page("unread", published="2023-02-01", retrieved_at="last week")  # Not a time: the date stands.
        self.assertEqual(self.live.seen_from([backdated, undated, after, unread, self.annual.id]),
                         {backdated: "2023-03-05", undated: "2023-03-05", after: "2023-03-08", unread: "2023-02-01",
                          self.annual.id: "2023-02-24"})
        before, on = self.at("2023-03-04"), self.at("2023-03-05")
        self.assertEqual({r.id for r in before.list_records(kind="Source").records}, {self.annual.id, unread})
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-03-04"):
            before.read_source_text(backdated)
        self.assertEqual({r.id for r in on.list_records(kind="Source").records},
                         {self.annual.id, unread, backdated, undated})
        self.assertEqual(on.read_source_text(undated), "undated: deposits fell.")
        # A Source written at a cutoff cannot have been fetched after it.
        with self.assertRaisesRegex(ValueError, "written as of 2023-03-04 cannot have been fetched after it"):
            before.ingest_source(description="Late", document_text="Late.", author_id="agent",
                                 attributes={"published": "2023-02-01", "retrieved_at": fetched})
        kept = on.ingest_source(description="Same day", document_text="Same day.", author_id="agent",
                                attributes={"published": "2023-02-01", "retrieved_at": fetched})
        self.assertEqual(on.seen_from([kept.id]), {kept.id: "2023-03-05"})

    def test_a_file_created_with_an_earlier_rule_is_read_by_this_one(self):
        march = self.at("2023-03-01")
        finding = march.create("Finding", text="Deposits were $173.1 billion.", author_id="agent",
                               attributes={"basis": "disclosed"},
                               citations=[{"source_id": self.annual.id, "quote": "Deposits"}])
        march.close()
        self.live.close()
        with closing(sqlite3.connect(self.path)) as sql, sql:  # As an earlier version left it: Findings always seen.
            sql.execute("DROP VIEW record_visibility")
            sql.execute("CREATE VIEW record_visibility AS SELECT record_key, '' AS visible_from FROM records")
        for read_only in (False, True):
            with self.subTest(read_only=read_only), RecordStore(self.path, as_of="2023-02-28",
                                                                read_only=read_only) as day:
                self.assertEqual(day.list_records(kind="Finding").records, ())
                self.assertEqual(day.seen_from([finding.id, self.undated.id]),
                                 {finding.id: "2023-03-01", self.undated.id: None})
                with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-28"):
                    day.connections(finding.id)  # The link's view reads the record's, by this rule too.
        with closing(sqlite3.connect(self.path)) as sql:  # Opening it rewrote nothing in the file.
            self.assertIn("'' AS visible_from", sql.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'record_visibility'").fetchone()[0])

    def test_records_written_at_a_cutoff_are_seen_from_it(self):
        then = self.at("2023-02-24")
        finding = then.create("Finding", text="Uninsured deposits were 96% of the total.", author_id="agent",
                              attributes={"basis": "inference"})
        model = then.create("Model", text="Deposit outflow model", author_id="agent")
        then.create_link(finding.id, model.id, "raises", author_id="agent")
        then.create_link(finding.id, self.bank.id, "about", author_id="agent")
        self.assertEqual(self.at("1999-01-01").read(self.bank.id), self.bank)  # Entities are always seen.
        before = self.at("2023-02-23")
        self.assertEqual(before.list_records(kind="Finding").records, ())
        self.assertEqual(before.connections(self.bank.id).links, ())
        for store in (then, self.at("2023-03-01"), self.live):
            reached = {r.record.id for r in store.expand([self.bank.id], depth=2).reached}
            self.assertEqual(reached, {self.bank.id, finding.id, model.id})
            self.assertEqual([m.id for m in store.list_records(kind="Model").records], [model.id])

    def test_links_need_their_stamp_and_both_ends(self):
        then = self.at("2023-02-24")
        first = then.create("Finding", text="First", author_id="agent", attributes={"basis": "inference"})
        second = then.create("Finding", text="Second", author_id="agent", attributes={"basis": "inference"})
        link = self.at("2023-03-01").create_link(second.id, first.id, "depends_on", author_id="agent")
        self.assertEqual(then.connections(first.id).links, ())
        self.assertEqual([r.record.id for r in then.expand([first.id]).reached], [first.id])
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
            then.read_link(link.id)
        self.assertEqual(then.relation_usage(), ())
        march = self.at("2023-03-01")
        self.assertEqual(march.connections(first.id).links, (link,))
        self.assertEqual([u.links for u in march.relation_usage()], [1])
        # Neither a later inference nor its link to an earlier record is seen in February.
        late = march.create("Finding", text="Hindsight", author_id="agent", attributes={"basis": "inference"})
        march.create_link(late.id, first.id, "qualifies", author_id="agent")
        self.assertEqual(self.at("2023-02-24").connections(first.id).links, ())
        self.assertEqual(len(self.live.connections(first.id).links), 2)

    def test_writes_cannot_reach_what_the_cutoff_hides(self):
        then = self.at("2023-02-24")
        hidden = self.at("2023-03-10").create("Finding", text="Written later", author_id="agent",
                                              attributes={"basis": "inference"})
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
            then.create("Finding", text="Closed.", author_id="agent", attributes={"basis": "disclosed"},
                        citations=[{"source_id": self.later.id, "quote": "closed"}])
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
            then.create_link(self.bank.id, hidden.id, "raises", author_id="agent")
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
            then.patch(hidden.id, author_id="agent", text="Changed")
        with self.assertRaisesRegex(KeyError, "not visible as of 2023-02-24"):
            then.contribute(author_id="agent", records=[{"ref": "f", "kind": "Finding", "text": "x"}],
                            links=[{"from_id": "f", "to_id": hidden.id, "relation": "qualifies"}])
        self.assertEqual(then.list_records(kind="Finding").records, ())  # Nothing was written.
        self.assertEqual(self.live.read(hidden.id), hidden)

    def test_the_cutoff_must_be_a_date(self):
        for value in ("2023-2-24", "2023-02-30", "2023-02-24T00:00", 20230224, ""):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "as_of must be a date"):
                RecordStore(self.path, as_of=value)

    def test_published_layers_keep_the_stamps(self):
        then = self.at("2023-02-24")
        finding = then.create("Finding", text="Stamped", author_id="agent", attributes={"basis": "inference"})
        link = then.create_link(finding.id, self.bank.id, "about", author_id="agent")
        published = self.path.with_name("base.sqlite")
        self.live.export_layer(published, version="1")
        with RecordStore(self.path.with_name("fund.sqlite"), layer="fund") as fund:
            fund.attach_layer(published)
            self.assertEqual((fund.read(finding.id).as_of, fund.read_link(link.id).as_of), ("2023-02-24",) * 2)
            self.assertEqual(fund.read(self.annual.id).as_of, self.annual.as_of)
        with RecordStore(self.path.with_name("fund.sqlite"), layer="fund", as_of="2023-02-23") as fund:
            self.assertEqual({r.id for r in fund.list_records().records}, {self.bank.id})
