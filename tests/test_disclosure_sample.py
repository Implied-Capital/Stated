"""Selected public filing excerpts. The catalog check is opt-in and outside the offline suite."""

from hashlib import sha256
import json
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5
import unittest

from stated import LayerWriter, RecordStore
from stated.base_disclosures import build
from stated.pull import pull
from stated.demo import define_disclosure
from stated.disclosures import record_disclosure


SAMPLE = json.loads(Path(__file__).with_name("disclosure_sample.json").read_bytes())
CUSTOMERS = "customer_concentration"
DEALS = "proposed_acquisitions"


def check_catalog(path):
    """Compare the selected text with each original, at the filing date, through a local catalog or base."""
    for item in SAMPLE:
        with RecordStore(path, read_only=True, as_of=item["published"][:10]) as db:
            record = db.read(item["source"])
            actual = db.read_source_text(record.id, start_byte=item["start"], end_byte=item["end"])
            if (actual != item["quote"] or any(record.attributes[k] != item[k]
                                                for k in ("cik", "published", "accession", "url"))):
                raise ValueError(f"check {item['accession']} at {item['start']}")
            print(item["accession"], item["start"], item["end"], "matched")


class DisclosureSampleTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "sample.sqlite"
        self.db = self.enterContext(RecordStore(self.path))
        self.entities = {}
        for key in (CUSTOMERS, DEALS):
            define_disclosure(self.db, key, start="2022-01-01", author_id="sample")

    def company(self, cik):
        if cik not in self.entities:
            self.entities[cik] = self.db.create("Entity", author_id="sample", text="Issuer " + cik,
                                                 attributes={"cik": cik}).id
        return self.entities[cik]

    def write(self, item, key, changes):
        subject = self.company(item["cik"])
        quote = item["quote"]
        self.assertEqual(sha256(quote.encode()).hexdigest(), item["sha256"])
        self.assertEqual(len(quote.encode()), item["end"] - item["start"])
        with RecordStore(self.path, as_of=item["published"][:10]) as db:
            source = db.ingest_source(description=item["accession"], document_text=quote, author_id="sample",
                                      attributes={"published": item["published"], "url": item["url"]})
            for change in changes:
                change.update(text=quote, citations=[{"source_id": source.id, "quote": quote}])
            record_disclosure(db, key, subject, text="Selected disclosure", author_id="sample", changes=changes)
            rows = db.relationships(subject)
            for row in rows:
                self.assertEqual(row.citations[0]["quote"], quote)
                if row.other_id:
                    self.assertIn(row, db.relationships(row.other_id))
            return rows

    def test_published_readings_match_the_pinned_sample(self):
        from stated import base_disclosures
        release = json.loads(Path(base_disclosures.__file__).with_name("base.json").read_bytes())
        sample = Path(__file__).with_name("disclosure_sample.json")
        self.assertEqual(release["additions"][0]["input_sha256"], sha256(sample.read_bytes()).hexdigest())

    def test_named_end_customer_and_anonymous_direct_sales(self):
        apple = self.company("0000320193")
        for item, cik, period, shares, channel in zip(
                SAMPLE[:3], ("0000772406", "0001045810", "0001730168"), ("2026", "2026", "2025"),
                ((.91,), (.22, .14), (.32,)), ("multiple contract manufacturers", "direct", "distributor"), strict=True):
            self.assertEqual(item["cik"], cik)
            self.assertIn(channel, item["quote"])
            named = "Apple Inc." in item["quote"]
            changes = []
            for i, share in enumerate(shares):
                self.assertIn(f"{round(100*share)}" + (" percent" if named else "%"), item["quote"])
                attributes = {"value": share, "period": period, "named": named, "channel": channel,
                              "approximate": "approximately" in item["quote"]}
                identity = {"other_id": apple} if named else {"label": f"{period} customer {i+1}"}
                changes.append(identity | {"attributes": attributes})
            rows = self.write(item, CUSTOMERS, changes)
            self.assertEqual({row.value: row.other_id for row in rows},
                             {share: apple if cik == "0000772406" else None for share in shares})
            self.assertEqual(len(rows), len(shares))
        self.assertEqual(len(self.db.list_records(kind="Entity").records), 4)

    def test_fixed_cash_stock_and_private_targets_until_close_or_termination(self):
        cases = [
            ("0000789019", "0000718877", "Activision Blizzard", "$95.00", "closed", "2023-10-13",
             {"cash_per_share": 95, "currency": "USD", "shares_per_share": 0}),
            ("0000093410", "0000004447", "Hess", "1.0250 shares", "closed", "2025-07-18",
             {"cash_per_share": 0, "currency": "USD", "shares_per_share": 1.025}),
            ("0000796343", None, "Figma", "merge with and into Figma", "terminated", "2023-12-17", {}),
        ]
        for i, (buyer, target, label, terms, status, resolved, legs) in enumerate(cases):
            offer, outcome = SAMPLE[3+2*i:5+2*i]
            self.assertEqual((offer["cik"], outcome["cik"]), (buyer, buyer))
            self.assertIn(terms, offer["quote"])
            self.assertIn(label, outcome["quote"])
            self.assertIn("completed" if status == "closed" else "terminate", outcome["quote"])
            identity = {"other_id": self.company(target)} if target else {"label": label}
            attrs = legs | {"status": "proposed", "announced": offer["published"][:10]}
            row, = self.write(offer, DEALS, [identity | {"attributes": attrs}])
            self.assertEqual(row.other_id, self.entities.get(target))
            for field, value in legs.items():
                self.assertEqual(self.db.read(row.id).attributes[field], value)
            changed = attrs | {"status": status, "resolved": resolved}
            self.assertEqual(self.write(outcome, DEALS, [identity | {"attributes": changed}]), ())
            with RecordStore(self.path, as_of=offer["published"][:10], read_only=True) as db:
                self.assertEqual(db.relationships(self.company(buyer)), (row,))
            if status == "terminated":
                with RecordStore(self.path, as_of=resolved, read_only=True) as db:
                    self.assertEqual(db.relationships(self.company(buyer)), (row,))
        self.assertEqual(len(self.db.list_records(kind="Entity").records), 5)


class PublishedDisclosureTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.work / "base.sqlite"
        self.sample = Path(__file__).with_name("disclosure_sample.json")
        self.out = self.work / "release"
        writer = LayerWriter(self.path, name="base", version="1", author_id="test")
        for key in (CUSTOMERS, DEALS):
            define_disclosure(writer._store, key, start="2022-01-01", author_id="sample")
        ciks = {row["cik"] for row in SAMPLE} | {"0000320193", "0000718877", "0000004447"}
        self.ids = {cik: str(uuid5(NAMESPACE_URL, cik)) for cik in ciks}
        for cik, identity in self.ids.items():
            writer.entity(identity, "Company " + cik, {"cik": cik})
        for row in SAMPLE:
            writer.source(row["source"], row["accession"], " " * row["start"] + row["quote"],
                          about=[self.ids[row["cik"]]], attributes={
                              field: row[field] for field in ("cik", "published", "url", "accession")})
        writer.seal()
        with RecordStore(self.path) as db:
            db.start_own_layer()

    def publication(self):
        from unittest.mock import patch
        self.enterContext(patch.dict("os.environ", {"STATED_FETCH": ""}))
        entry = build(self.path, self.sample, self.out)
        self.assertEqual((entry["readings"], entry["issuers"]), (9, 6))
        self.assertEqual(entry["input_sha256"], sha256(self.sample.read_bytes()).hexdigest())
        listing = {"layer": "base", "versions": [{"version": "1", "additions": [entry]}]}

        def fetch(request, timeout):
            if request.selector == "/versions.json":
                return io.BytesIO(json.dumps(listing).encode())
            return (self.out / entry["file"]).open("rb")

        return fetch

    def test_additions_are_checked_and_coexist_with_other_readings(self):
        fetch = self.publication()
        with RecordStore(self.path) as db:
            self.assertFalse(db.feature_values(CUSTOMERS).values)
            mine = db.create("Entity", text="Private company", author_id="user")
            self.assertEqual(len(pull(db, "https://local.test", open_url=fetch).applied), 1)
            self.assertEqual(db.read(mine.id), mine)
            self.assertEqual(pull(db, "https://local.test", open_url=fetch).applied, [])
            self.assertEqual(len(db.layers()), 2)
            cirrus, = db.relationships(self.ids["0000320193"], kind="customer")
            self.assertEqual((cirrus.value, db.read(cirrus.id).layer), (0.91, "base"))
            self.assertEqual(cirrus.citations[0]["start_byte"], SAMPLE[0]["start"])
            anonymous = db.relationships(self.ids["0001045810"], kind="customer")
            self.assertEqual({item.value: item.other_id for item in anonymous}, {0.22: None, 0.14: None})
            self.assertEqual(len(db.feature_values(DEALS).values), 6)
        for day, expected in (("2023-12-17", 1), ("2023-12-18", 0)):
            with RecordStore(self.path, as_of=day, read_only=True) as db:
                self.assertEqual(len(db.relationships(self.ids["0000796343"])), expected)

    def test_map_examples_require_the_dated_readings(self):
        from stated.ui.map import browse
        self.assertEqual(browse(self.path, "2026-12-11")["examples"], [])
        fetch = self.publication()
        with RecordStore(self.path) as db:
            pull(db, "https://local.test", open_url=fetch)
        self.assertEqual(browse(self.path, "2022-01-17")["examples"], [])
        proposal, = browse(self.path, "2022-01-18")["examples"]
        self.assertEqual(proposal["id"], self.ids["0000789019"])
        cirrus, nvidia, deal = browse(self.path, "2026-05-21")["examples"]
        self.assertEqual(deal, proposal)
        self.assertEqual(nvidia["id"], self.ids["0001045810"])
        data = browse(self.path, cirrus["date"], identity=cirrus["id"])
        sale, = data["relationships"]
        self.assertTrue(sale["disclosure"]["approximate"])
        self.assertEqual(sale["citations"][0]["quote"], SAMPLE[0]["quote"])

    def test_mismatched_filing_discards_release_and_preserves_input(self):
        changed = self.work / "wrong.json"
        changed.write_text(json.dumps(SAMPLE[:-1] + [SAMPLE[-1] | {"accession": "different"}]))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            build(self.path, changed, self.out)
        self.assertFalse(self.out.exists())
        with RecordStore(self.path, read_only=True) as db:
            self.assertFalse(db.feature_values(CUSTOMERS).values)


if __name__ == "__main__":
    import sys
    check_catalog(sys.argv[1])
