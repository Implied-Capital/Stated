"""Checksums and compression shared by base builds and daily updates."""

import gzip
from hashlib import file_digest
from pathlib import Path
import shutil

from .releases import _cik


def _hashes(directory, cik):
    rows = f"companies/{_cik(cik)}.json" if cik is not None else "values.parquet"
    hashes = {}
    for name in ("release.json", "definition.json", "members.json", rows):
        with (Path(directory) / name).open("rb") as file:
            hashes[name] = file_digest(file, "sha256").hexdigest()
    return hashes


def _pack(source, folder, prefix):
    path = folder / "packed.gz"
    with source.open("rb") as file, gzip.open(path, "wb", compresslevel=4) as packed:
        shutil.copyfileobj(file, packed, 1 << 20)
    with path.open("rb") as file:
        checksum = file_digest(file, "sha256").hexdigest()
    name = f"{prefix}-{checksum}.sqlite.gz"
    path.rename(folder / name)
    return name, checksum
