from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.market import closes, decisions, observations


EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples" / "tables"


class MarketTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "research.sqlite"
        self.store = self.enterContext(RecordStore(self.path))
        self.calendar = self.table("calendar", "2025-12-31")
        self.membership = self.table("membership", "2026-01-02T21:10:00Z")
        self.returns = self.table("returns", "2026-01-06T22:00:00Z")

    def table(self, name, published, extra=""):
        text = (EXAMPLES / f"{name}.csv").read_text(encoding="utf-8")
        return self.store.ingest_table(description=name, table_text=text + extra, author_id="test", allow_duplicate=True,
                                       attributes={"published": published}).id

    def panel(self, **changes):
        options = dict(calendar=self.calendar, membership=self.membership, returns=self.returns,
                       convention="total_simple_usd")
        with RecordStore(self.path, read_only=True, as_of="2026-01-06") as reader:
            return observations(reader, **(options | changes))

    def test_two_listings_one_delisting_missing_and_zero(self):
        panel = self.panel()
        self.assertEqual(len(panel), 7)
        self.assertEqual({row.issuer_id for row in panel[:2]}, {"issuer-01"})
        self.assertEqual([row.security_id for row in panel], ["listing-" + letter for letter in "ABABCAC"])
        self.assertEqual([row.return_value for row in panel], [0.01, 0, -0.02, None, 0.012, 0.002, None])
        self.assertEqual((panel[3].return_row, panel[6].return_row), (5, None))
        self.assertEqual(panel[0].return_known, "2026-01-06T22:00:00Z")
        self.assertEqual(panel[0].membership_known, "2026-01-02T21:10:00Z")
        with RecordStore(self.path, as_of="2026-01-05", read_only=True) as earlier:
            with self.assertRaises(KeyError):
                observations(earlier, calendar=self.calendar, membership=self.membership,
                             returns=self.returns, convention="total_simple_usd")

    def test_decisions_require_known_membership_and_positive_tradability_before_close(self):
        calendar = self.table("closes", "2025-12-31")
        flags = self.table("tradability", "2025-12-31")
        options = dict(calendar=calendar, membership=self.membership, tradability=flags)
        rows = decisions(self.store, **options)
        self.assertEqual([row.security_id for row in rows], ["listing-" + letter for letter in "ABCAC"])
        self.assertEqual([row.excluded for row in rows],
                         [None, "not_tradable", "unknown_tradability", None, "unknown_tradability"])
        self.assertEqual(rows[0].close, "2026-01-05T21:00:00Z")
        self.assertEqual((rows[0].membership_row, rows[0].tradability_row), (2, 4))
        self.assertIsNone(rows[2].tradability_known)  # The flag stamped at the close is too late.
        self.assertIsNone(rows[-1].tradability_row)
        with RecordStore(self.path, as_of="2026-01-05", read_only=True) as earlier:
            self.assertEqual(decisions(earlier, **options), rows[:3])
        # A release date alone cannot establish availability on the same day.
        options["membership"] = self.table("membership", "2026-01-02")
        self.assertEqual([row.date for row in decisions(self.store, **options)], [row.date for row in rows])
        options["membership"] = self.table("membership", "2025-12-31")
        earlier = decisions(self.store, **options)
        self.assertEqual([row.close for row in earlier[:2]], ["2026-01-02T21:00:00Z"] * 2)
        options["tradability"] = self.table("tradability", "2026-01-06")
        self.assertTrue(all(row.excluded == "unknown_tradability" for row in decisions(self.store, **options)))

    def test_bad_close_or_ambiguous_tradability(self):
        for extra, error in (("2026-01-07,2026-01-07", "closing timestamp"),
                             ("2026-01-07,2026-01-07T16:00:00", "time zone"),
                             ("2026-01-07,2026-01-08T00:00:00Z", "UTC date"),
                             ("2026-01-06,2026-01-06T14:00:00Z", "duplicate calendar")):
            with self.assertRaisesRegex(ValueError, error):
                closes(self.store, self.table("closes", "2025-12-31", extra))
        with self.assertRaisesRegex(ValueError, "not known"):
            closes(self.store, self.table("closes", "2026-01-02T21:00:00Z"))
        for extra, error in (("listing-C,2026-01-06,yes,2026-01-05", "true, false"),
                             ("listing-C,2026-01-04,true,2026-01-03", "outside"),
                             ("listing-A,2026-01-06,false,2026-01-05", "duplicate")):
            with self.assertRaisesRegex(ValueError, error):
                decisions(self.store, calendar=self.table("closes", "2025-12-31"), membership=self.membership,
                          tradability=self.table("tradability", "2025-12-31", extra))

    def test_malformed_or_ambiguous_inputs_are_rejected(self):
        for name, extra, message in (
            ("membership", "issuer-02,listing-A,2026-01-05,,2025-12-31", "overlapping"),
            ("membership", "issuer-02,listing-C,2026-01-06,2026-01-05,2025-12-31", "end after"),
            ("calendar", "2026-01-02", "duplicate calendar"),
            ("returns", "listing-A,2026-01-04,0.02,total_simple_usd,2026-01-04", "outside the trading calendar"),
            ("returns", "listing-A,2026-01-02,0.02,total_simple_usd,2026-01-02", "duplicate security"),
            ("returns", "listing-B,2026-01-06,0.02,total_simple_usd,2026-01-06", "no known membership"),
            ("returns", "listing-C,2026-01-06,NaN,total_simple_usd,2026-01-06", "invalid return"),
        ):
            with self.subTest(extra), self.assertRaisesRegex(ValueError, message):
                release = "2026-01-06" if name == "returns" else "2025-12-31"
                self.panel(**{name: self.table(name, release, extra)})
        with self.assertRaisesRegex(ValueError, "must use"):
            self.panel(convention="price_simple_usd")

    def test_sector_and_exposure_templates_are_typed_imports_to_distinct_entities(self):
        for field, keys in (("issuer_id", ["issuer-01", "issuer-02"]),
                            ("security_id", ["listing-A", "listing-B", "listing-C"])):
            for key in keys:
                self.store.create("Entity", text=key, attributes={field: key}, author_id="test")
        for source, feature, field, period, options, count in (
            ("sectors", "sector", "issuer_id", "period", {"type": "category", "categories": ["industrial", "consumer"]}, 2),
            ("exposures", "size_z", "security_id", "date", {"type": "number"}, 3),
        ):
            self.store.define_feature(key=feature, instructions=source, author_id="test", **options)
            result = self.store.import_feature(feature, self.table(source, "2026-01-05T21:30:00Z"), author_id="test",
                                               identity={field: field}, period=period, published="available", value=feature)
            self.assertEqual(result["added"], count)
