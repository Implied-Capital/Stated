"""The SQLite module Stated uses: Python's own when it links 3.51.3 or later, otherwise the build that installs
with Stated (sqlean.py, the same interface over a newer SQLite). Import `sqlite3` from here, never directly, so
one process opens a research file through one copy of SQLite; two copies on one file can break its locks."""

import sqlite3

MIN_SQLITE = (3, 51, 3)  # The first release with the WAL-reset fix: https://sqlite.org/wal.html

if sqlite3.sqlite_version_info < MIN_SQLITE:
    try:
        import sqlean as sqlite3
    except ImportError:  # No wheel for this platform. The store then says how to get a newer SQLite.
        pass

OLD_SQLITE = (f"SQLite {MIN_SQLITE[0]}.{MIN_SQLITE[1]}.{MIN_SQLITE[2]}+ is required for the WAL-reset fix. "
              f"This Python links SQLite {sqlite3.sqlite_version}. Run `pip install sqlean.py`, "
              "or use a Python with a newer SQLite, such as one that uv or Homebrew installs.")


class _Blob:
    """One stored value read by byte range in SQL, for a module without `Connection.blobopen`."""

    def __init__(self, db, table: str, column: str, row: int):
        self._read = lambda start, size: db.execute(
            f"SELECT substr({column}, ?, ?) FROM {table} WHERE rowid = ?", (start + 1, size, row)).fetchone()[0]
        found = db.execute(f"SELECT length({column}) FROM {table} WHERE rowid = ?", (row,)).fetchone()
        if found is None or found[0] is None:
            raise sqlite3.OperationalError(f"no such rowid: {row}")
        self._size, self._at = found[0], 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __len__(self):
        return self._size

    def seek(self, offset: int):
        self._at = offset

    def read(self, size: int = -1) -> bytes:
        size = self._size - self._at if size < 0 else min(size, self._size - self._at)
        body = bytes(self._read(self._at, size)) if size > 0 else b""
        self._at += len(body)
        return body


def blobopen(db, table: str, column: str, row: int):
    """Read-only access to one value's bytes: the module's own handle, or the same reads in SQL."""
    return db.blobopen(table, column, row, readonly=True) if hasattr(db, "blobopen") else _Blob(db, table, column, row)
