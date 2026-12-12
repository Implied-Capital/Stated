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
        with self.assertRaisesRegex(ValueError, "distinct lines"):
            revenue(self.db, base, mix | {"again": mix["Power"]})
