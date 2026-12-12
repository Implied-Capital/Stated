"""Save paired forecast runs beside a research database, outside the graph."""

from dataclasses import asdict
from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .attribution import explain
from .scoring import compare


def _write(path, value):
    path.write_text(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")


def save(database, baseline, candidate, rules, *, portfolios=None, label, inputs, config=None):
    """Write both models' forecasts before comparing or explaining their outcomes."""
    path = Path(database)
    if not path.is_file() or path.is_symlink():
        raise ValueError("use a local research database")
    if not isinstance(label, str) or not label.strip() or not inputs:
        raise ValueError("give the comparison a name and describe its inputs")
    root = path.with_name(path.name + ".risk")
    if root.is_symlink():
        raise ValueError("expected a local reports directory")
    root.mkdir(exist_ok=True)
    identifier = uuid4().hex
    created = datetime.now(UTC).isoformat()
    summary = {"id": identifier, "created": created, "label": label, "inputs": inputs,
               "evaluation": asdict(rules), "portfolios": portfolios or {},
               "retrospective": rules.first_close <= created[:10], "dates": []}
    with TemporaryDirectory(prefix=".building-", dir=root) as tmp:
        folder = Path(tmp)
        _write(folder / "plan.json", summary)
        left, right = [], []
        for a, b in zip(baseline.forecasts(config=config), candidate.forecasts(config=config), strict=True):
            if (a.close, a.horizon) != (b.close, b.horizon):
                raise ValueError("both models must use identical trading closes")
            day = a.close[:10]
            if a.horizon == 1:
                summary["dates"].append(day)
            left.append(a)
            right.append(b)

        for a, b in zip(baseline.sessions, candidate.sessions, strict=True):
            if a.returns != b.returns or set(a.securities) != set(b.securities):
                raise ValueError("both models must use identical outcomes and membership")
        tails = {}
        if portfolios:
            from .tails import portfolio_risk
            tails = {name: portfolio_risk(rows, baseline.sessions, portfolios)
                     for name, rows in (("baseline", left), ("candidate", right))}
        for i, (a, b) in enumerate(zip(left, right)):
            record = {"baseline": a.export(), "candidate": b.export()}
            if tails:
                record["portfolio_risk"] = {
                    name: {book: row.export() if (row := path[a.horizon][i // 2]) else None
                           for book, path in books.items()} for name, books in tails.items()}
            _write(folder / f"{a.close[:10]}-{a.horizon}.json", record)
        summary["scores"] = compare(left, right, baseline.sessions, rules, portfolios=portfolios, tails=tails)
        for forecast, outcome in zip(right[::2], candidate.sessions[1:]):
            observed = {s: outcome.returns[s][0] for s in forecast.securities
                        if s in outcome.returns and outcome.returns[s][0] is not None}
            _write(folder / f"{forecast.close[:10]}-moves.json",
                   {"outcome": outcome.close, "attribution": explain(forecast, observed) if observed else {}})
        _write(folder / "summary.json", summary)
        folder.rename(root / identifier)
    return root / identifier
