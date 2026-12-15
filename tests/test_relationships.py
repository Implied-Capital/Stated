from contextlib import redirect_stdout
from importlib.util import find_spec
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import Feature, RecordStore
from stated.cli import main


class RelationshipTests(unittest.TestCase):
    """A relationship is a Variable about its subject and linked `with` its other end, written under a feature
    definition; the ones standing as of a date are read from both ends."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.supplier = db.create("Entity", text="Acme Components", author_id="setup").id
            self.buyer = db.create("Entity", text="Borealis Motors", author_id="setup").id
            self.other = db.create("Entity", text="Cascade Air", author_id="setup").id
            self.customers = db.define_feature(author_id="researcher", key="named_customers", type="count",
                                               instructions="How many customers the annual report names.").id
            self.growth = db.define_feature(author_id="researcher", key="growth", type="number",
                                            instructions="Revenue growth.").id

    def at(self, day):
        db = RecordStore(self.path, as_of=day)
        self.addCleanup(db.close)
        return db

    def customer(self, db, party, value=None, *, subject=None, updates=None, **attributes):
        links = [{"from_id": "r", "to_id": subject or self.supplier, "relation": "about"},
                 {"from_id": "r", "to_id": party, "relation": "with"}]
        if updates:
            links.append({"from_id": "r", "to_id": updates, "relation": "updates"})
        return db.contribute(author_id="agent", records=[{
            "ref": "r", "kind": "Variable", "text": "A customer named in the annual report.",
            "attributes": {"set": self.customers, "kind": "customer", "key": f"customer:{party}", "value": value,
                           "units": "share of revenue"} | attributes}], links=links).records["r"]

    def test_a_relationship_is_read_from_both_ends_with_its_value(self):
        db = self.at("2023-03-01")
        written = self.customer(db, self.buyer, 0.31)
        self.customer(db, self.other)
        mine = db.relationships(self.supplier)
        self.assertEqual([(r.kind, r.other, r.value) for r in mine],
                         [("customer", "Borealis Motors", 0.31), ("customer", "Cascade Air", None)])
        theirs = db.relationships(self.buyer)
        self.assertEqual([(r.id, r.subject, r.other_id, r.as_of) for r in theirs],
                         [(written.id, "Acme Components", self.buyer, "2023-03-01")])
        self.assertEqual(db.relationships(self.supplier, kind="supplier"), ())

    def test_a_change_is_a_new_version_and_an_end_is_a_retirement_each_seen_from_its_date(self):
        first = self.customer(self.at("2023-03-01"), self.buyer, 0.31)
        second = self.at("2024-03-01").patch(first.id, author_id="agent", attributes={"value": 0.22})
        self.assertNotEqual(second.id, first.id)
        self.at("2025-03-01").patch(second.id, author_id="agent", attributes={"retired": True})
        seen = lambda day: [(r.value, r.as_of) for r in self.at(day).relationships(self.buyer)]
        self.assertEqual(seen("2022-12-31"), [])
        self.assertEqual(seen("2023-12-31"), [(0.31, "2023-03-01")])
        self.assertEqual(seen("2024-12-31"), [(0.22, "2024-03-01")])
        self.assertEqual(seen("2025-12-31"), [])
        # Named again after it ended: a new version of the same relationship, not a second one.
        ended = self.at("2025-12-31").list_records(kind="Variable", where={"retired": True}).records[0]
        self.customer(self.at("2026-03-01"), self.buyer, 0.12, updates=ended.id)
        self.assertEqual(seen("2026-12-31"), [(0.12, "2026-03-01")])

    def test_a_subject_has_one_standing_relationship_of_a_key(self):
        db = self.at("2023-03-01")
        self.customer(db, self.buyer, 0.31)
        with self.assertRaisesRegex(ValueError, "is already the relationship customer:"):
            self.customer(self.at("2024-03-01"), self.buyer, 0.22)
        self.customer(self.at("2024-03-01"), self.buyer, 0.4, subject=self.other)  # Another subject's own.

    def test_a_relationship_needs_its_kind_its_key_and_a_definition(self):
        db = self.at("2023-03-01")
        for change, message in (({"kind": None}, "needs `kind`"), ({"key": "customer:"}, "`key` is its kind"),
                                ({"key": f"supplier:{self.buyer}"}, "`key` is its kind"),
                                ({"set": "named_customers"}, "full ID"), ({"value": "a third"}, "a number, or null"),
                                ({"feature": self.growth}, "one Variable is not both")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                self.customer(db, self.buyer, **({"value": 0.31} | change))
        with self.assertRaisesRegex(ValueError, "has the key customer:"):
            self.customer(db, self.buyer, 0.31, key=f"customer:{self.other}")
        with self.assertRaisesRegex(ValueError, "not its subject"):
            self.customer(db, self.supplier)
        with self.assertRaisesRegex(ValueError, "runs from a relationship"):
            db.create_link(self.supplier, self.buyer, "with", author_id="agent")
        self.assertEqual(db.relationships(self.supplier), ())
        with RecordStore(self.path) as undated, self.assertRaisesRegex(ValueError, "cutoff"):
            self.customer(undated, self.buyer, 0.31)

    def test_relationships_leave_a_subject_s_feature_values_and_formulas_alone(self):
        db = self.at("2023-03-01")
        self.customer(db, self.buyer, 0.31)
        db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "One is named.",
                                                   "attributes": {"key": "named_customers", "feature": self.customers, "value": 1}}],
                      links=[{"from_id": "v", "to_id": self.supplier, "relation": "about"}])
        self.assertEqual([v["value"] for v in db.feature_values("named_customers").values], [1])
        self.assertEqual(len(db.state_rows(entity_id=self.supplier)), 1)

    def test_the_command_lists_them_and_a_read_only_session_may_run_it(self):
        self.customer(self.at("2023-03-01"), self.buyer, 0.31)
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--db", str(self.path), "--read-only", "--as-of", "2023-12-31", "relationships", self.buyer])
        listed = json.loads(out.getvalue())["relationships"]
        self.assertEqual((code, [(r["kind"], r["subject"], r["value"]) for r in listed]),
                         (0, [("customer", "Acme Components", 0.31)]))


class SetTests(unittest.TestCase):
    """A feature whose value is a set keeps one value, the set's head, and its members are relationships."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.company = db.create("Entity", text="Vistra Corp", author_id="setup", attributes={"cik": "0001692819"}).id
            self.buyer = db.create("Entity", text="Borealis Motors", author_id="setup").id
            self.mix = db.define_feature(author_id="researcher", key="business_mix", type="number", min=0, max=1,
                                         units="share of revenue", categories=["power generation", "retail electricity", "other"],
                                         instructions="Revenue by business line, as shares.").id
            self.named = db.define_feature(author_id="researcher", key="named_customers", type="count",
                                           instructions="How many customers the annual report names.").id

    def at(self, day):
        db = RecordStore(self.path, as_of=day)
        self.addCleanup(db.close)
        return db

    def write(self, db, definition, key, head, members, updates=None):
        """One commit: the members given as (kind, member or Entity ID, value[, the version it updates]), then the head."""
        records = [{"ref": "head", "kind": "Variable", "text": key, "attributes": {"key": key, "feature": definition, "value": head}}]
        links = [{"from_id": "head", "to_id": self.company, "relation": "about"}]
        if updates:
            links.append({"from_id": "head", "to_id": updates, "relation": "updates"})
        for index, (kind, end, value, *before) in enumerate(members):
            closed = definition == self.mix
            records.append({"ref": f"m{index}", "kind": "Variable", "text": f"{kind} {end}", "attributes": {
                "set": definition, "kind": kind, "key": f"{kind}:{end}", "value": value} | ({"member": end} if closed else {})})
            links.append({"from_id": f"m{index}", "to_id": self.company, "relation": "about"})
            if not closed:
                links.append({"from_id": f"m{index}", "to_id": end, "relation": "with"})
            if before:
                links.append({"from_id": f"m{index}", "to_id": before[0], "relation": "updates"})
        return db.contribute(author_id="agent", records=records, links=links).records

    def test_shares_over_a_closed_list_are_members_and_their_sum_is_the_feature_s_value(self):
        db = self.at("2023-03-01")
        made = self.write(db, self.mix, "business_mix", 0.97, [("business_mix", "power generation", 0.92),
                                                                ("business_mix", "retail electricity", 0.05)])
        self.assertEqual([(r.kind, r.other_id, r.value) for r in db.relationships(self.company)],
                         [("business_mix", None, 0.92), ("business_mix", None, 0.05)])
        self.assertEqual([v["value"] for v in db.feature_values("business_mix").values], [0.97])
        later = self.at("2024-03-01")  # The mix moved: the member that changed, then the head.
        self.write(later, self.mix, "business_mix", 0.99, [("business_mix", "power generation", 0.94, made["m0"].id)],
                   updates=made["head"].id)
        table = later.member_table("business_mix")
        self.assertEqual(table.columns[:6], ("subject_id", "subject", "cik", "feature", "kind", "member"))
        self.assertEqual([(row[2], row[5], row[9], row[10], row[12]) for row in table.rows],
                         [("0001692819", "power generation", "2023-03-01", 0.92, False),
                          ("0001692819", "power generation", "2024-03-01", 0.94, False),
                          ("0001692819", "retail electricity", "2023-03-01", 0.05, False)])
        self.assertEqual(len(self.at("2023-12-31").member_table("business_mix").rows), 2)
        self.assertEqual(len(later.member_table("business_mix", start="2024-01-01").rows), 1)

    @unittest.skipUnless(find_spec("pandas"), "install the features extra")
    def test_concentration_preserves_the_last_member_release(self):
        with RecordStore(self.path) as db:
            report = db.ingest_source(description="Item 1", document_text="All revenue from generation.",
                                      author_id="loader", attributes={"published": "2024-02-27T21:01:11Z"})
        db = self.at("2024-03-01")
        written = self.write(db, self.mix, "business_mix", 1, [("business_mix", "power generation", 1)])
        db.patch(written["m0"].id, author_id="agent",
                 citations=[{"source_id": report.id, "quote": "All revenue from generation."}])
        mix = Feature.shares("business_mix", db=self.path)
        df = (mix ** 2).sum().compute("hhi")
        self.assertEqual(str(df.hhi_available.iloc[0]), "2024-02-27 21:01:11+00:00")
        member, = df.inputs.iloc[0][0]["members"]
        self.assertEqual(member["citations"][0]["source_id"], report.id)

    @unittest.skipUnless(find_spec("pandas"), "install the features extra")
    def test_concentration_tracks_standing_shares_and_rejects_partial_allocations(self):
        import pandas as pd

        first = self.write(self.at("2022-03-01"), self.mix, "business_mix", 1,
                           [("business_mix", "power generation", .6), ("business_mix", "other", .401)])
        partial = self.write(self.at("2023-03-01"), self.mix, "business_mix", .9,
                             [("business_mix", "other", .3, first["m1"].id)], first["head"].id)
        later = self.at("2024-03-01")
        later.patch(partial["m0"].id, author_id="agent", attributes={"retired": True})
        last = self.write(later, self.mix, "business_mix", 1, [("business_mix", "retail electricity", .4)],
                          partial["head"].id)

        mix = Feature.shares("business_mix", db=self.path, axis="business_line")
        concentration = (mix ** 2).sum(axis="business_line")
        df = concentration.compute("hhi")
        self.assertAlmostEqual(df.hhi.iloc[0], (.6**2 + .401**2) / 1.001**2)
        self.assertTrue(pd.isna(df.hhi.iloc[1]))
        self.assertAlmostEqual(df.hhi.iloc[2], .52)
        self.assertEqual({m["id"] for m in df.inputs.iloc[2][0]["members"]}, {first["m0"].id, last["m0"].id})
        pd.testing.assert_frame_equal(df.iloc[:2], concentration.compute("hhi", as_of="2023-12-31"))
        self.assertAlmostEqual((1 / concentration).compute("effective").effective.iloc[-1], 1 / .52)
        self.assertAlmostEqual((2 * mix).sum().compute("total").total.iloc[0], 2)

    @unittest.skipUnless(find_spec("pandas"), "install the features extra")
    def test_share_axis_and_missing_members(self):
        self.write(self.at("2022-03-01"), self.mix, "business_mix", None, [])
        mix = Feature.shares("business_mix", db=self.path)
        self.assertTrue(mix.sum().compute("value").value.isna().all())
        with self.assertRaisesRegex(ValueError, "closed list"):
            Feature.shares("named_customers", db=self.path).sum().compute("value")
        with self.assertRaisesRegex(ValueError, "axis"):
            mix.sum(axis="date")
        with self.assertRaisesRegex(ValueError, "sum"):
            (mix ** 2).compute("value")
        with self.assertRaisesRegex(ValueError, "exponent"):
            mix ** -1

    def test_a_head_that_disagrees_with_its_members_is_refused(self):
        db = self.at("2023-03-01")
        with self.assertRaisesRegex(ValueError, "standing members sum to 0.97"):
            self.write(db, self.mix, "business_mix", 0.5, [("business_mix", "power generation", 0.92),
                                                           ("business_mix", "retail electricity", 0.05)])
        made = self.write(db, self.mix, "business_mix", 0.92, [("business_mix", "power generation", 0.92)])
        later = self.at("2024-03-01")
        with self.assertRaisesRegex(ValueError, "standing members sum to 0.92"):
            later.patch(made["head"].id, author_id="agent", attributes={"value": 0.6})
        with self.assertRaisesRegex(ValueError, "is null about this subject"):
            later.patch(made["head"].id, author_id="agent", attributes={"value": None})
        later.patch(made["m0"].id, author_id="agent", attributes={"retired": True})  # The split is no longer disclosed.
        later.patch(made["head"].id, author_id="agent", attributes={"value": None})
        self.assertEqual(later.relationships(self.company), ())
        self.assertEqual(len(self.at("2023-12-31").relationships(self.company)), 1)

    def test_a_member_is_on_the_list_and_of_the_definition_s_type(self):
        db = self.at("2023-03-01")
        for members, message in (([("business_mix", "shipping", 0.1)], "names one of its categories"),
                                 ([("business_mix", "other", 1.4)], "is not a value of a member"),
                                 ([("business_mix", "other", "most")], "is not a value of a member")):
            with self.subTest(members=members), self.assertRaisesRegex(ValueError, message):
                self.write(db, self.mix, "business_mix", 0.1, members)
        with self.assertRaisesRegex(ValueError, "has no categories"):
            db.contribute(author_id="agent", records=[{"ref": "r", "kind": "Variable", "text": "x", "attributes": {
                "set": self.named, "kind": "customer", "key": "customer:other", "member": "other"}}])
        with RecordStore(self.path) as undated, self.assertRaisesRegex(ValueError, "a feature has categories when"):
            undated.define_feature(author_id="researcher", key="flags", type="boolean", categories=["a", "b"], instructions="x")

    def test_a_count_that_has_members_is_how_many_stand(self):
        db = self.at("2023-03-01")
        with self.assertRaisesRegex(ValueError, "1 of its members stand"):
            self.write(db, self.named, "named_customers", 3, [("customer", self.buyer, 0.31)])
        made = self.write(db, self.named, "named_customers", 1, [("customer", self.buyer, 0.31)])
        later = self.at("2024-03-01")
        later.patch(made["m0"].id, author_id="agent", attributes={"retired": True})
        self.assertEqual(later.patch(made["head"].id, author_id="agent", attributes={"value": 0}).attributes["value"], 0)
        row = later.member_table("named_customers").rows[-1]
        self.assertEqual((row[6], row[7], row[9], row[12]), (self.buyer, "Borealis Motors", "2024-03-01", True))

    def test_a_run_gives_a_session_the_members_standing_and_a_shape_the_store_accepts(self):
        from stated import feature_runs
        made = self.write(self.at("2023-03-01"), self.mix, "business_mix", 0.97,
                          [("business_mix", "power generation", 0.92), ("business_mix", "retail electricity", 0.05)])
        with RecordStore(self.path) as db:
            definition = db.read_feature("business_mix")
        day = "2024-03-01"
        standing = feature_runs._standing_members(self.path, [definition], self.company, day)
        self.assertEqual([m["member"] for m in standing[self.mix]], ["power generation", "retail electricity"])
        prompt = feature_runs._prompt([definition], self.company, "Vistra Corp", day, "agent", "No new documents.",
                                      feature_runs._latest_values(self.path, [definition], self.company, day), standing)
        self.assertIn("each member is one of: power generation, retail electricity, other.", prompt)
        self.assertIn("write nothing, even after reading a newer report: confirm the value instead", prompt)
        self.assertIn(f"- retail electricity: Variable {made['m1'].id}, as of 2023-03-01, value 0.05", prompt)
        shape = json.loads(next(line for line in prompt.splitlines() if line.startswith('{"ref": "m1"')))
        shape["attributes"] |= {"key": "business_mix:retail electricity", "member": "retail electricity", "value": None,
                                "retired": True}
        del shape["citations"]  # The line retired: the company stopped reporting it.
        later = self.at(day)
        later.contribute(author_id="agent", records=[shape, {"ref": "head", "kind": "Variable", "text": "business_mix", "attributes": {
            "key": "business_mix", "feature": self.mix, "value": 0.92}}], links=[
            {"from_id": "m1", "to_id": self.company, "relation": "about"}, {"from_id": "m1", "to_id": made["m1"].id, "relation": "updates"},
            {"from_id": "head", "to_id": self.company, "relation": "about"}, {"from_id": "head", "to_id": made["head"].id, "relation": "updates"}])
        self.assertEqual([r.value for r in later.relationships(self.company)], [0.92])
        plain = feature_runs._prompt([later.read_feature("named_customers")], self.company, "Vistra Corp", day, "agent", "None.")
        self.assertNotIn("is a set", plain)

    def test_a_member_on_a_closed_list_takes_its_feature_s_key_as_its_kind(self):
        with self.assertRaisesRegex(ValueError, "has the kind 'business_mix', not 'revenue_share'"):
            self.write(self.at("2023-03-01"), self.mix, "business_mix", 0.92, [("revenue_share", "power generation", 0.92)])

    def test_the_command_writes_the_members_as_a_file(self):
        self.write(self.at("2023-03-01"), self.mix, "business_mix", 0.92, [("business_mix", "power generation", 0.92)])
        out, target = io.StringIO(), self.path.with_name("members.csv")
        with redirect_stdout(out):
            code = main(["--db", str(self.path), "members", "business_mix", "--out", str(target)])
        self.assertEqual((code, json.loads(out.getvalue())["rows"]), (0, 1))
        self.assertEqual(target.read_text().splitlines()[1].split(",")[3:6], ["business_mix", "business_mix", "power generation"])


if __name__ == "__main__":
    unittest.main()
