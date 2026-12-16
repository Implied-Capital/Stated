from contextlib import closing
import unittest
import unittest.mock

from stated import RecordStore
from stated import _sqlite
from stated._sqlite import MIN_SQLITE, OLD_SQLITE, sqlite3


class SQLiteChoiceTests(unittest.TestCase):
    def test_the_module_in_use_has_the_fix_and_full_text_search(self):
        self.assertGreaterEqual(sqlite3.sqlite_version_info, MIN_SQLITE)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE docs USING fts5(text)")

    def test_byte_ranges_read_in_sql_match_the_stored_value(self):
        body = "Net sales rose 4% — volume fell.".encode("utf-8") * 5000
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE content (id INTEGER PRIMARY KEY, body BLOB)")
            db.execute("INSERT INTO content VALUES (7, ?)", (body,))
            for opened in (_sqlite._Blob(db, "content", "body", 7), _sqlite.blobopen(db, "content", "body", 7)):
                with opened as blob:
                    self.assertEqual(len(blob), len(body))
                    blob.seek(len(body) - 10)
                    self.assertEqual(blob.read(1), body[-10:-9])
                    self.assertEqual(blob.read(100), body[-9:])
                    self.assertEqual(blob.read(1), b"")
                    blob.seek(0)
                    self.assertEqual(blob.read(), body)
            with self.assertRaises(sqlite3.OperationalError):
                _sqlite._Blob(db, "content", "body", 8)

    def test_an_old_sqlite_is_refused_with_the_way_to_get_a_newer_one(self):
        with unittest.mock.patch.object(sqlite3, "sqlite_version_info", (3, 51, 2)), \
                self.assertRaisesRegex(RuntimeError, "pip install sqlean.py"):
            RecordStore(":memory:")
        self.assertIn("WAL-reset", OLD_SQLITE)


if __name__ == "__main__":
    unittest.main()
