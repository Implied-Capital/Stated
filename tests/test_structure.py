from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stated import RecordStore
from stated.demo import define_disclosure
from stated.disclosures import record_disclosure

try:
    import numpy as np
except ImportError:
    np = None
else:
    from stated.risk.forecast import Session
    from stated.risk.panel import Panel
    from stated.risk.structure import Pair, customers


@unittest.skipIf(np is None, "install the risk extra")
class StructureTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "research.sqlite"
        self.db = self.enterContext(RecordStore(self.path))
        self.issuers = [self.db.create("Entity", text=name, author_id="test").id for name in ("A", "B", "C")]
        self.pair = Pair(*self.issuers[:2])
        for key in ("customer_concentration", "proposed_acquisitions"):
            define_disclosure(self.db, key, start="2024-01-01", author_id="test")
        sessions = []
        for i in range(1, 6):
            close = f"2024-01-0{i}T21:00:00Z"
            returns = {s: (0.01 * i, close) for s in ("a", "b", "c")}
            sessions.append(Session(close, ("a", "b", "c"), np.ones((3, 1)), returns, {"issuers": self.issuers}))
        self.panel = Panel(("market",), ("market",), tuple(sessions))

    def change(self, day, text, attributes, *, kind="customer_concentration", late=False):
        with RecordStore(self.path, as_of=day) as db:
            stamp = day + ("T21:05:00Z" if late else "T15:00:00Z")
            source = db.ingest_source(description="Report", document_text=text, author_id="test",
                                      attributes={"published": stamp})
            change = {"other_id": self.pair.other, "text": text, "attributes": attributes,
                      "citations": [{"source_id": source.id, "quote": text}]}
            result = record_disclosure(db, kind, self.pair.subject, text="Reading", changes=[change], author_id="test")
            return result.records["member0"].id

    def test_directed_share_uses_only_an_eligible_link_and_retirement(self):
        attrs = {"named": True, "period": "2023", "value": .4}
        first = self.change("2024-01-02", "B was 40% of sales.", attrs)
        pairs = {"AB": self.pair, "BA": Pair(self.pair.other, self.pair.subject)}
        before = customers(self.db, self.panel, pairs)
        second = self.change("2024-01-03", "B was 25% of sales.", attrs | {"value": .25}, late=True)
        self.change("2024-01-04", "B is no longer a customer.", attrs | {"retired": True}, late=True)
        result = customers(self.db, self.panel, pairs)
        self.assertEqual([s.exposures[0, 1] for s in result.sessions], [0, .4, .4, .25, 0])
        self.assertEqual([s.exposures[1, 1] for s in result.sessions], [0, 1, 1, 1, 0])
        self.assertTrue(all(not s.exposures[:, 2].any() for s in result.sessions))
        for i, record in ((2, first), (3, second)):
            readings = result.sessions[i].diagnostics["readings"]["customer:AB"]
            self.assertEqual(readings, {"a": record, "b": record})
        self.assertEqual([f.export() for f in before.forecasts()][:6], [f.export() for f in result.forecasts()][:6])
        self.assertNotIn("readings", self.panel.sessions[0].diagnostics)
        with self.assertRaisesRegex(ValueError, "distinct"):
            customers(self.db, self.panel, {"one": self.pair, "two": self.pair})

    def test_forecast_keeps_component_choices_even_without_eligible_readings(self):
        from stated.risk.deals import deals
        from stated.risk.residuals import unnamed
        pairs = {"AB": self.pair}
        linked = customers(self.db, self.panel, pairs)
        combined = unnamed(deals(self.db, linked, pairs, prices={}), window=3)
        pairs.clear()
        daily, monthly, *_ = combined.forecasts()
        self.assertEqual(daily.export()["model"], "stated-factor-v1")
        components = daily.export()["settings"]["components"]
        self.assertEqual([item["kind"] for item in components],
                         ["customer_concentration", "proposed_acquisitions", "residuals"])
        for item in components[:2]:
            self.assertEqual(item["pairs"]["AB"], {"subject": self.pair.subject, "other": self.pair.other})
            self.assertEqual(item["identity"], "id")
            self.assertEqual(item["definition_id"], self.db.read_feature(item["kind"]).id)
        self.assertEqual(components[2]["window"], 3)
        self.assertEqual(next(self.panel.forecasts()).settings["components"], [])
        self.assertEqual(len(next(linked.forecasts()).settings["components"]), 1)
        components[0]["pairs"].clear()
        self.assertIn("AB", monthly.settings["components"][0]["pairs"])
        self.assertIn("AB", next(combined.forecasts()).settings["components"][0]["pairs"])

    def test_unlisted_and_ambiguous_counterparties_are_excluded(self):
        self.change("2024-01-01", "B was 40%.", {"named": True, "period": "2023", "value": .4})
        base = self.panel.sessions[0]
        ambiguous = replace(base, diagnostics={"issuers": [*self.issuers[:2], self.issuers[1]]})
        excluded = replace(base, securities=("a",), exposures=np.ones((1, 1)),
                           diagnostics={"issuers": self.issuers[:1]})
        for session in (ambiguous, excluded):
            panel = replace(self.panel, sessions=(session,))
            row = customers(self.db, panel, {"AB": self.pair}).sessions[0]
            self.assertFalse(row.exposures[:, 1].any())
            self.assertEqual(row.diagnostics["missing"]["customer:AB"]["a"], "unmatched_or_ambiguous_endpoint")

    def test_added_revenue_and_cosine_keep_the_conventional_columns(self):
        import runpy
        from stated.risk.panel import panel
        from stated.risk.structure import revenue
        script = Path(__file__).resolve().parents[1] / "docs" / "examples" / "risk" / "example.py"
        example = runpy.run_path(str(script))
        dates = ["2025-01-02", "2025-01-03"]
        mix, sector, size, inputs = example["prepare"](self.db, self.path, dates)
        base = panel(self.db, industries={"sector": sector}, styles={"size": size}, **inputs)
        shares = revenue(self.db, base, mix)
        cosine = revenue(self.db, base, mix, similarity=True)
        x, y = shares.sessions[0].exposures, cosine.sessions[0].exposures
        np.testing.assert_array_equal(x[:, :-2], base.sessions[0].exposures)
        np.testing.assert_array_equal(y[:, :-2], base.sessions[0].exposures)
        np.testing.assert_allclose(x[:, -2:].sum(axis=1), 1)
        np.testing.assert_allclose(np.linalg.norm(y[:, -2:], axis=1), 1)
        self.assertEqual(cosine.blocks[-1], "peers")
        self.assertEqual(shares.blocks[-1], "industry")
        controls, extra = next(cosine.forecasts()).settings["components"]
        self.assertEqual(controls["columns"]["style:size"]["scale"], size.scale)
        self.assertEqual(controls["columns"]["industry:sector"]["feature"], sector.feature)
        self.assertEqual(extra["kind"], "similarity")
        power = extra["columns"]["similarity:Power"]
        self.assertEqual(power["member"], mix["Power"].member)
        self.assertEqual(power["definition_id"], self.db.read_feature(mix["Power"].feature).id)
        self.assertEqual(next(shares.forecasts()).settings["components"][1]["kind"], "revenue")
        with self.assertRaisesRegex(ValueError, "distinct lines"):
            revenue(self.db, base, mix | {"again": mix["Power"]})

    def test_mixed_deal_needs_timely_prices_and_stops_at_public_resolution(self):
        from stated.risk.deals import deals
        kind = "proposed_acquisitions"
        terms = {"status": "proposed", "announced": "2024-01-01", "cash_per_share": 30,
                 "currency": "USD", "shares_per_share": 0.5}
        record = self.change("2024-01-01", "A offers $30 and half a share.", terms, kind=kind, late=True)
        prices = {(s.close[:10], "a"): (20, s.close[:10] + "T20:00:00Z") for s in self.panel.sessions}
        prices["2024-01-03", "a"] = (30, "2024-01-03T22:00:00Z")
        args = dict(pairs={"AB": self.pair}, prices=prices)
        first = deals(self.db, self.panel, **args)
        self.change("2024-01-04", "A and B terminated.", terms | {"status": "terminated", "resolved": "2024-01-04"},
                    kind=kind, late=True)
        result = deals(self.db, self.panel, **args)
        self.assertEqual([f.export() for f in result.forecasts()][:8], [f.export() for f in first.forecasts()][:8])
        self.assertEqual([s.exposures[1, 1] for s in result.sessions], [0, .25, 0, .25, 0])
        self.assertEqual([s.exposures[1, 2] for s in result.sessions], [0, .75, 0, .75, 0])
        self.assertEqual(result.sessions[1].diagnostics["deals"][0]["member"], record)
        self.assertEqual(result.sessions[2].diagnostics["missing"]["deal:stock:AB"]["a"], "late_price")
        self.assertFalse(result.sessions[-1].diagnostics["deals"])

    def test_cash_and_stock_revisions_require_explicit_legs(self):
        from stated.risk.deals import deals
        fields = {"announced": "2024-01-01", "status": "proposed", "cash_per_share": 30, "currency": "USD"}
        for i, terms in enumerate(({}, {"shares_per_share": 0}, {"cash_per_share": 0, "shares_per_share": 1})):
            self.change(f"2024-01-0{i+1}", f"Updated offer {i}.", fields | terms, kind="proposed_acquisitions")
        panel = deals(self.db, self.panel, {"AB": self.pair}, prices={})
        self.assertEqual(panel.sessions[0].diagnostics["missing"]["deal:stock:AB"]["b"], "incomplete_terms")
        np.testing.assert_array_equal(panel.sessions[1].exposures[:, 1:], [[0, 0], [0, 1], [0, 0]])
        np.testing.assert_array_equal(panel.sessions[2].exposures[:, 1:], [[1, 0], [1, 0], [0, 0]])

    def test_announced_results_revisions_horizons_and_estimated_spillover(self):
        from stated.risk.events import Results, schedules
        definition = self.db.define_feature(key="results", type="date", instructions="Next session.", author_id="test")
        days = [s.close[:10] for s in self.panel.sessions]

        def announce(day, target, old=None, late=False):
            with RecordStore(self.path, as_of=day) as db:
                stamp = day + ("T21:30:00Z" if late else "T14:00:00Z")
                text = "Results expected on " + target
                source = db.ingest_source(description="Notice", document_text=text,
                                          attributes={"published": stamp}, author_id="test")
                record = {"ref": "v", "kind": "Variable", "text": text,
                          "attributes": {"feature": definition.id, "key": "results", "value": target},
                          "citations": [{"source_id": source.id, "quote": text}]}
                links = [{"from_id": "v", "to_id": self.issuers[0], "relation": "about"}]
                if old:
                    links.append({"from_id": "v", "to_id": old, "relation": "updates"})
                return db.contribute(records=[record], links=links, author_id="test").records["v"].id

        def run(panel):
            scheduled = schedules(self.db, panel, definition.id, calendar=days)
            return list(Results(scheduled, {"a": ["b"]}).forecasts())

        initial = announce(days[0], days[2])
        before = run(self.panel)
        revision = announce(days[1], days[3], initial, late=True)
        next_notice = announce(days[3], days[4], revision)
        after = run(self.panel)
        self.assertEqual([f.export() for f in before[:4]], [f.export() for f in after[:4]])
        self.assertEqual(after[0].diagnostics["active_events"], [])
        self.assertEqual(after[0].settings["components"], [
            {"kind": "schedule", "definition_id": definition.id, "identity": "id"}])
        self.assertEqual(after[0].settings["event_peers"], {"a": ["b"]})
        self.assertEqual(after[1].diagnostics["active_events"], ["a"])
        self.assertEqual(after[2].diagnostics["events"]["a"]["reading"], initial)
        self.assertEqual(after[4].diagnostics["events"]["a"]["reading"], revision)
        self.assertEqual(after[6].diagnostics["readings"]["results:a"]["b"], next_notice)
        self.assertEqual(after[6].diagnostics["event_observations"], 2)
        self.assertGreater(after[6].diagnostics["event_variance"], 0)
        self.assertGreater(after[6].diagnostics["spillover"], 0)
        self.assertEqual(after[8].diagnostics["schedule_gaps"]["a"], "unknown_or_elapsed")
        self.assertTrue(all(np.linalg.eigvalsh(f.covariance()).min() >= -1e-12 for f in after))
        prefix = run(replace(self.panel, sessions=self.panel.sessions[:3]))
        self.assertEqual([f.export() for f in prefix], [f.export() for f in after[:6]])
