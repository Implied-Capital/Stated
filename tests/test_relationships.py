from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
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
        db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "Three are named.",
                                                   "attributes": {"key": "named_customers", "feature": self.customers, "value": 3}}],
                      links=[{"from_id": "v", "to_id": self.supplier, "relation": "about"}])
        self.assertEqual([v["value"] for v in db.feature_values("named_customers").values], [3])
        self.assertEqual(len(db.state_rows(entity_id=self.supplier)), 1)

    def test_the_command_lists_them_and_a_read_only_session_may_run_it(self):
        self.customer(self.at("2023-03-01"), self.buyer, 0.31)
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--db", str(self.path), "--read-only", "--as-of", "2023-12-31", "relationships", self.buyer])
        listed = json.loads(out.getvalue())["relationships"]
        self.assertEqual((code, [(r["kind"], r["subject"], r["value"]) for r in listed]),
                         (0, [("customer", "Acme Components", 0.31)]))


if __name__ == "__main__":
    unittest.main()
