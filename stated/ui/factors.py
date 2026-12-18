"""Read only completed exports alongside this database. No numerical dependencies."""

import csv
import json
import re

from ..utils.dates import _day


def reports(database, trial=None, date=None):
    root = database.with_name(database.name + ".factors")
    if root.is_symlink():
        raise ValueError("expected a local reports directory")
    if not trial:
        summaries = []
        for path in sorted(root.glob("*/trial.json")):
            if re.fullmatch("[0-9a-f]{32}", path.parent.name) and not path.parent.is_symlink() and not path.is_symlink():
                summary = json.loads(path.read_bytes())
                if summary["id"] != path.parent.name:
                    raise ValueError("report ID does not match its directory")
                summaries.append(summary)
        return sorted(summaries, key=lambda item: item["created"], reverse=True)
    if not re.fullmatch("[0-9a-f]{32}", trial):
        raise ValueError("invalid trial ID")
    folder = root / trial
    if folder.is_symlink() or not (folder / "trial.json").is_file():
        raise KeyError(trial)
    name = "exposures.csv" if date else "diagnostics.json"
    path = folder / name
    if path.is_symlink():
        raise ValueError("expected a local report")
    if not date:
        return json.loads(path.read_bytes()) if path.exists() else []
    _day(date, "return date")
    with path.open(encoding="utf-8", newline="") as file:
        return [row for row in csv.DictReader(file) if row["return_date"] == date]
