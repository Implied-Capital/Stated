from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.demo import define_disclosure
from stated.disclosures import record_disclosure
from stated.relationships import members
from stated.ui.map import browse


CUSTOMERS = "customer_concentration"
DEALS = "proposed_acquisitions"


class DisclosureTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "research.sqlite"
        with RecordStore(self.path) as db:
            self.subject, self.first, self.second = [
                db.create("Entity", text=name, author_id="test").id for name in ("Mills", "Fir", "Ash")]
            for feature in (CUSTOMERS, DEALS):
                define_disclosure(db, feature, start="2024-01-01", author_id="test")

    def day(self, date):
        return self.enterContext(RecordStore(self.path, as_of=date))

    def cite(self, db, text):
        source = db.ingest_source(description="Report", document_text=text, author_id="test",
                                  attributes={"published": db.as_of + "T16:00:00Z"})
        return {"source_id": source.id, "quote": text}

    def write(self, db, feature, changes, **options):
        return record_disclosure(db, feature, self.subject, text="Reading", changes=changes,
                                 author_id="test", **options).records["head"]

    def test_unknown_explicit_absence_zero_and_anonymous_share(self):
        first = self.day("2024-01-01")
        self.assertEqual(first.feature_values(CUSTOMERS).values, ())
        self.assertIsNone(self.write(first, CUSTOMERS, [], unknown=True).attributes["value"])
        second = self.day("2024-02-01")
        with self.assertRaisesRegex(ValueError, "explicit absence"):
            self.write(second, CUSTOMERS, [])
        absent = self.cite(second, "We have no customers.")
        self.assertEqual(self.write(second, CUSTOMERS, [], citations=[absent]).attributes["value"], 0)
        third = self.day("2025-02-01")
        with self.assertRaisesRegex(ValueError, "silence"):
            self.write(third, CUSTOMERS, [], unknown=True)
        quote = self.cite(third, "In 2024 Fir accounted for 0% of revenue and Customer A accounted for 21%.")
        named = {"other_id": self.first, "citations": [quote], "text": "Fir accounted for 0%.",
                 "attributes": {"named": True, "value": 0, "period": "2024"}}
        anonymous = {"label": "2024 Customer A", "citations": [quote], "text": "Customer A accounted for 21%.",
                     "attributes": {"named": False, "value": 0.21, "period": "2024"}}
        with self.assertRaisesRegex(ValueError, "anonymous customer"):
            self.write(third, CUSTOMERS, [named | {"attributes": anonymous["attributes"]}])
        with self.assertRaisesRegex(ValueError, "duplicate change"):
            self.write(third, CUSTOMERS, [named, named])
        with self.assertRaisesRegex(ValueError, "quote not found"):
            self.write(third, CUSTOMERS, [named, anonymous | {"citations": [quote | {"quote": "missing"}]}])
        self.assertFalse(third.relationships(self.subject))
        self.assertEqual(self.write(third, CUSTOMERS, [named, anonymous]).attributes["value"], 2)
        self.assertEqual({item.other_id: item.value for item in third.relationships(self.subject)},
                         {self.first: 0, None: 0.21})
        self.assertEqual(third.relationships(self.first)[0].subject_id, self.subject)
        self.assertEqual(second.relationships(self.subject), ())
        result = browse(self.path, third.as_of, identity=self.subject)
        labels = {item["other_id"]: item["disclosure"] for item in result["relationships"]}
        self.assertEqual(labels[None], {"named": False, "label": "2024 Customer A", "period": "2024"})
        self.assertEqual(labels[self.first], {"named": True, "period": "2024"})

    def test_reverse_deal_view_keeps_zero_and_does_not_fill_in_terms(self):
        day = self.day("2025-03-01")
        evidence = self.cite(day, "The offer includes no cash. Other terms are undisclosed.")
        attrs = {"cash_per_share": 0, "currency": "EUR", "status": "proposed", "announced": day.as_of}
        self.write(day, DEALS, [{"other_id": self.first, "text": "The offer includes no cash.",
                                 "attributes": attrs, "citations": [evidence]}])
        result = browse(self.path, day.as_of, identity=self.first)
        deal, = result["relationships"]
        self.assertEqual(deal["disclosure"], attrs)
        self.assertNotIn("shares_per_share", deal["disclosure"])
        self.assertEqual(deal["subject_id"], self.subject)

    def test_two_deals_resolve_independently_and_only_with_dated_evidence(self):
        first = self.day("2024-01-01")
        offer = self.cite(first, "Mills announced offers of EUR 15 per share for both Fir and Ash.")
        terms = {"status": "proposed", "announced": first.as_of, "cash_per_share": 15, "currency": "EUR"}
        bids = [{"other_id": party, "citations": [offer], "text": "Offer at EUR 15.", "attributes": terms}
                for party in (self.first, self.second)]
        self.assertEqual(self.write(first, DEALS, bids).attributes["value"], 2)
        second = self.day("2024-03-01")
        close = self.cite(second, "Mills completed its acquisition of Fir on March 1.")
        closed = bids[0] | {"text": "Closed.", "attributes": terms | {"status": "closed", "resolved": second.as_of}}
        with self.assertRaisesRegex(ValueError, "cite the closing"):
            self.write(second, DEALS, [closed])
        with self.assertRaisesRegex(ValueError, "only closing"):
            self.write(second, DEALS, [closed | {"attributes": terms | {"retired": True}}])
        self.assertEqual(len(second.relationships(self.subject)), 2)
        head = self.write(second, DEALS, [closed | {"citations": [close]}])
        self.assertEqual(head.attributes["value"], 1)
        self.assertFalse(second.relationships(self.first))
        remaining, = second.relationships(self.subject)
        self.assertEqual((remaining.other_id, remaining.as_of), (self.second, first.as_of))
        third = self.day("2024-04-01")
        stop = self.cite(third, "Ash and Mills terminated the agreement on April 1.")
        end = bids[1] | {"text": "Terminated.", "citations": [stop],
                         "attributes": terms | {"status": "terminated", "resolved": third.as_of}}
        self.assertEqual(self.write(third, DEALS, [end]).attributes["value"], 0)
        self.assertFalse(third.relationships(self.second))
        self.assertEqual(len(first.relationships(self.subject)), 2)
        self.assertEqual(len(second.relationships(self.subject)), 1)
        self.assertEqual({item["status"] for item in members(third, DEALS, self.subject, ended=True)},
                         {"closed", "terminated"})
        self.assertEqual(len(third.member_table(DEALS).rows), 4)
