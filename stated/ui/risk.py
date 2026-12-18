"""Read completed risk comparisons from the local database's report directory."""

import json
import re

from ..utils.dates import _day


def _load(path):
    if path.is_symlink() or not path.is_file():
        raise KeyError(path.name)
    return json.loads(path.read_bytes())


def reports(database, trial=None, date=None, horizon=None):
    root = database.with_name(database.name + ".risk")
    if root.is_symlink():
        raise ValueError("expected local reports")
    if not trial:
        if date or horizon:
            raise ValueError("select a report")
        summaries = []
        for path in root.glob("*/summary.json"):
            identifier = path.parent.name
            if (re.fullmatch("[0-9a-f]{32}", identifier) and not path.parent.is_symlink()
                    and not path.is_symlink()):
                summaries.append(reports(database, identifier))
        return sorted(summaries, key=lambda item: item["created"], reverse=True)
    if not re.fullmatch("[0-9a-f]{32}", trial):
        raise ValueError("invalid trial ID")
    folder = root / trial
    if folder.is_symlink():
        raise KeyError(trial)
    summary = _load(folder / "summary.json")
    if summary["id"] != trial:
        raise ValueError("mismatched report ID")
    if not date and not horizon:
        return summary
    if horizon not in ("1", "21") or not date:
        raise ValueError("select a date and horizon")
    _day(date, "forecast date")
    if date not in summary["dates"]:
        raise KeyError(date)
    forecasts = _load(folder / f"{date}-{horizon}.json")
    if horizon == "1" and date != summary["dates"][-1]:
        forecasts["moves"] = _load(folder / f"{date}-moves.json")
    return forecasts
