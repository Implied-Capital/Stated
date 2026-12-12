from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import RecordStore


EXAMPLES = Path(__file__).resolve().parents[1] / "docs" / "examples"


class ExampleTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"STATED_FETCH": "0", "STATED_SERVICE": "0"}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.example = runpy.run_path(str(EXAMPLES / "feature-run" / "example.py"))

    def test_stop_resume_and_export_daily_readings(self):
        replay = self.example["replay"]
        self.assertEqual(replay(self.folder, limit=1), {"requests": 1, "pending": 23, "readings": 1, "checks": 3})
        self.assertEqual(replay(self.folder), {"requests": 5, "pending": 0, "readings": 5, "checks": 22})
        with RecordStore(self.folder / "research.sqlite", read_only=True) as db:
            original = db.feature_values("employees")
            self.assertEqual(replay(self.folder), {"requests": 0, "pending": 0, "readings": 5, "checks": 22})
            self.assertEqual(db.feature_values("employees"), original)
            for row in original.values:
                passage, = row["evidence"]
                self.assertIn(passage["quote"], db.read_source_text(passage["source_id"]))
            table = db.feature_table(["employees", "hundreds"], start="2024-03-31", end="2026-03-31")
            self.assertEqual(len(table.rows), 2193)
            larch = {row[2]: row for row in table.rows if row[1] == "Larch Mills"}
            self.assertEqual(larch["2024-06-30"][3:7], (120, "2024-03-31", "2024-06-30", "2024-03-15T13:00:00Z"))
            self.assertEqual(larch["2025-03-31"][7], 1.45)

    def test_frozen_replay_cannot_write_to_the_live_workspace(self):
        self.example["prepare"](self.folder)
        with self.assertRaisesRegex(ValueError, "separate folder"):
            self.example["replay"](self.folder)
        with RecordStore(self.folder / "research.sqlite", read_only=True) as db:
            self.assertEqual(db.feature_values("employees").values, ())
