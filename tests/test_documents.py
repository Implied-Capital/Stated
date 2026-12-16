import gzip
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated import Documents, RecordStore


@unittest.skipUnless(find_spec("pandas"), "install the features extra")
class LocalDocuments(unittest.TestCase):
    def setUp(self):
        import pandas as pd
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "calls.sqlite"
        self.calls = Documents("earnings call", db=self.path)
        self.data = pd.DataFrame([dict(company="Acme", cik=7, available="2025-03-31T21:01:00-04:00",
                                       text="Orders up €5.\r\n", publisher="Archive", url="https://example.org/call")])
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("model")))

    def test_evidence_cutoff_type_and_idempotence(self):
        self.assertEqual(self.calls.add(self.data, author_id="me"), 1)
        self.assertEqual(self.calls.add(self.data), 0)
        Documents("note", self.path).add(self.data.assign(text="Orders from research."))
        self.assertTrue(self.calls.search("orders", as_of="2025-03-31").empty)
        hits = self.calls.search("orders", as_of="2025-04-01")
        self.assertEqual(hits.text.tolist(), ["Orders up €5.\r\n"])
        row = hits.iloc[0]
        self.assertEqual(row.available, "2025-04-01T01:01:00.000000Z")
        self.assertEqual(row.end_byte, len(row.text.encode()))
        with RecordStore(self.path, as_of="2025-04-01") as store:
            source = store.read(row.source_id)
            self.assertEqual(source.author_id, "me")
            self.assertFalse(source.attributes["redistributable"])
            self.assertEqual(source.attributes["publisher"], "Archive")
            self.assertEqual(row.url, "https://example.org/call")
            self.assertEqual(store._db.execute("SELECT count(*) FROM link_visibility WHERE visible_from <= ?",
                                               (store.as_of,)).fetchone()[0], 2)
        with RecordStore(self.path) as store:
            result = store.export_layer(self.folder / "export.sqlite", version="1")
            self.assertEqual(result.withheld, 2)

    def test_relative_files_csv_and_subject_without_cik(self):
        manifest = self.folder / "manifest.csv"
        manifest.write_text("subject,available,path\nrefinery,2025-02-01,a.txt\nrefinery,2025-03-02,b.md.gz\n")
        (self.folder / "a.txt").write_bytes(b"Demand rose.\r\n")
        (self.folder / "b.md.gz").write_bytes(gzip.compress(b"# Demand\nFlat."))
        self.assertEqual(self.calls.add(manifest), 2)
        self.assertEqual(self.calls.search("demand", as_of="2025-03-01").text.tolist(), ["Demand rose.\r\n"])
        self.assertEqual(len(self.calls.search("demand", as_of="2025-03-02")), 2)

    def test_bad_input_rolls_back_without_replacing_evidence(self):
        import pandas as pd
        for changes in [dict(available="2025-03-01T10:00"), dict(text=" "), dict(cik="invalid"),
                        dict(url="file:///bad"), dict(text="rewritten")]:
            with self.subTest(changes), self.assertRaisesRegex(ValueError, "row 2"):
                self.calls.add(pd.concat([self.data, self.data.assign(**changes)]))
            self.assertTrue(self.calls.search("orders", as_of="2025-04-01").empty)
        with self.assertRaisesRegex(ValueError, "text or path"):
            self.calls.add(self.data.assign(path="missing"))
        with patch.dict("os.environ", STATED_READ_ONLY="1"), self.assertRaisesRegex(ValueError, "read-only"):
            self.calls.add(self.data)
