from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.cli import main
from stated.demo import EXAMPLE, define_disclosure, prepare
from stated.ui.server import App

SKYWORKS = "8eea5931-b8a1-5b0d-9709-8fa56333e45a"


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict("os.environ", {"STATED_FETCH": "0", "STATED_SERVICE": "0",
                                                    "STATED_DB": str(self.folder / "personal.sqlite")}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))

    def test_first_run_no_agent_and_safe_repeat(self):
        with patch("stated.ui.server.run_app", return_value=0) as app, patch("stated.ui.server.install_skills") as skills:
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["demo", "--folder", str(self.folder)]), 0)
            skills.assert_not_called()
            path = self.folder / "skyworks.sqlite"
            app.assert_called_once_with(path, port=8765, open_browser=True)
        self.assertFalse((self.folder / "personal.sqlite").exists())
        before = path.read_bytes()
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["demo", "--folder", str(self.folder), "--prepare-only"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"database": str(path)})
        self.assertEqual(path.read_bytes(), before)
        other = self.folder / "other"
        other.mkdir()
        with RecordStore(other / path.name) as store:
            store.create("Entity", author_id="user", text="Personal")
        with self.assertRaisesRegex(ValueError, "another --folder"):
            prepare(other)

    def test_disclosure_templates_can_schedule_other_companies(self):
        with RecordStore(self.folder / "research.sqlite") as db:
            company = db.create("Entity", text="Sample", author_id="reader")
            with self.assertRaises(ValueError):
                define_disclosure(db, "customer_concentration", start="invalid", author_id="reader")
            self.assertEqual(db.list_features(), ())
            for key, every, expected in (("customer_concentration", "quarter", 1),
                                         ("proposed_acquisitions", "weekday", 3)):
                template = define_disclosure(db, key, start="2026-01-02", author_id="reader")
                self.assertEqual((template.type, template.every), ("count", every))
                self.assertIn("CIK", template.instructions)
                pending = db.pending_work(key, [company.id], end="2026-01-06")
                self.assertEqual(pending.total, expected)
                self.assertEqual(db.feature_values(key).values, ())

    def test_dates_counterparties_and_checked_excerpts(self):
        path = prepare(self.folder)
        before = path.read_bytes()
        app = App(path)
        self.assertIsNone(app.status()["ask"]["harness"])
        series = app.feature_series("proposed_acquisitions", SKYWORKS)
        self.assertEqual([point["as_of"] for point in series["points"]], ["2025-10-28", "2026-06-12"])
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(path), "--as-of", "2025-10-27", "relationships", SKYWORKS]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"relationships": []})
        with RecordStore(path, as_of="2025-10-28", read_only=True) as early:
            deal, = early.relationships(SKYWORKS)
            self.assertEqual((deal.other, len(deal.citations)), ("Qorvo, Inc.", 2))
            self.assertIn("announcing the execution", deal.citations[1]["quote"])
            self.assertEqual(early.read_feature(deal.set).every, "weekday")
        with RecordStore(path, as_of="2026-07-09", read_only=True) as later:
            self.assertEqual([(layer.name, layer.writable) for layer in later.layers()],
                             [("demo", True), ("base", False)])
            self.assertEqual(later.read(SKYWORKS).layer, "base")
            target, = later.relationships(SKYWORKS, kind="acquisition_target")
            self.assertEqual(later.read(target.id).layer, "base")
            self.assertEqual(target.id, series["members"][0]["id"])
            self.assertNotEqual(target.id, deal.id)
            terms = app.record(target.id)
            self.assertEqual(terms["attributes"]["cash_usd_per_share"], 32.5)
            self.assertEqual(terms["attributes"]["shares_per_share"], 0.96)
            self.assertEqual(terms["attributes"]["currency"], "USD")
            self.assertEqual(terms["attributes"]["announced"], "2025-10-28")
            self.assertIn("0.960", terms["citations"][0]["quote"])
            self.assertIn("proposed merger", terms["citations"][1]["quote"])
            customer, = later.relationships(SKYWORKS, kind="customer")
            self.assertEqual((customer.other, customer.value), ("Apple Inc.", 0.67))
            attributes = later.read(customer.id).attributes
            self.assertTrue(attributes["named"])
            self.assertEqual(attributes["period"], "FY2025")
            self.assertIn("distributors", attributes["channels"])
            self.assertEqual(later.read_feature(customer.set).every, "quarter")
            self.assertEqual(later.relationships(customer.other_id), (customer,))
            quote, = app.record(customer.id)["citations"]
            self.assertIn("67%", quote["quote"])
            self.assertEqual(later.read_source_text(quote["source"]), quote["quote"])
            for document in json.loads(EXAMPLE.read_bytes())["documents"].values():
                self.assertEqual(len(document["excerpt"].encode()),
                                 document["original_end_byte"] - document["original_start_byte"])
        self.assertEqual(path.read_bytes(), before)
