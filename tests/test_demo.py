from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore
from stated.cli import main
from stated.demo import EXAMPLE, prepare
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
            self.assertEqual((deal.other, len(deal.citations)), ("Qorvo, Inc.", 1))
        with RecordStore(path, as_of="2026-07-09", read_only=True) as later:
            target, = later.relationships(SKYWORKS, kind="acquisition_target")
            self.assertEqual(target.id, series["members"][0]["id"])
            self.assertNotEqual(target.id, deal.id)
            terms = app.record(target.id)
            self.assertEqual(terms["attributes"]["cash_usd_per_share"], 32.5)
            self.assertEqual(terms["attributes"]["shares_per_share"], 0.96)
            self.assertIn("0.960", terms["citations"][0]["quote"])
            self.assertIn("proposed merger", terms["citations"][1]["quote"])
            customer, = later.relationships(SKYWORKS, kind="customer")
            self.assertEqual((customer.other, customer.value), ("Apple Inc.", 0.67))
            self.assertEqual(later.relationships(customer.other_id), (customer,))
            quote, = app.record(customer.id)["citations"]
            self.assertIn("67%", quote["quote"])
            self.assertEqual(later.read_source_text(quote["source"]), quote["quote"])
            for document in json.loads(EXAMPLE.read_bytes())["documents"].values():
                self.assertEqual(len(document["excerpt"].encode()),
                                 document["original_end_byte"] - document["original_start_byte"])
        self.assertEqual(path.read_bytes(), before)
