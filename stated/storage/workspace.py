"""Resolve the local research file and initialize a missing filing catalog."""

import os
from pathlib import Path
import sys


def _workspace(db, *, create=True):
    from ..catalog.pull import start_from_catalog

    if os.environ.get("STATED_AS_OF") or os.environ.get("STATED_READ_ONLY") == "1":
        raise ValueError("Start feature work outside a fixed-cutoff or read-only session")
    path = db or os.environ.get("STATED_DB")
    if not path:
        local = Path("research.sqlite")
        path = local if local.is_file() else Path.home() / "Stated" / local
    path = Path(path).expanduser().resolve()
    if not path.exists():
        if not create:
            raise ValueError(f"No research file at {path}. Import documents or run a feature first.")
        print(f"Downloading the Stated filing catalog to {path}", file=sys.stderr)
        path.parent.mkdir(exist_ok=True, parents=True)
        start_from_catalog(path, layer="fund")
    return path
