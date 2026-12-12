"""Keep the same simulated market and conventional controls while adding one component at a time."""

import json
from pathlib import Path
import sys

from example import BOOKS, SEED, calendar, prepare
from stated import RecordStore
from stated.risk.panel import panel
from stated.risk.reports import save
from stated.risk.scoring import Evaluation
from stated.risk.structure import revenue


def main(folder):
    folder.mkdir(parents=True)
    path = folder / "research.sqlite"
    days = calendar()
    rules = Evaluation(days[40], days[-1])
    with RecordStore(path) as db:
        mix, sector, size, inputs = prepare(db, path, days)
        base = panel(db, industries={"sector": sector}, styles={"size": size}, **inputs)
        for label, candidate in [
            ("Revenue", revenue(db, base, mix)),
            ("Similarity", revenue(db, base, mix, similarity=True)),
        ]:
            report = save(path, base, candidate, rules, portfolios=BOOKS, label=label,
                          inputs={"seed": SEED, "tables": inputs, "mix": mix["Power"].feature})
            scores = json.loads((report / "summary.json").read_bytes())["scores"]
            for horizon in ("1", "21"):
                for family, row in scores[horizon].items():
                    diff = row["candidate_minus_baseline"]
                    print(label, horizon, family, diff["paired"], f"{diff['mean_diff']:.6f} ({diff['se']:.6f})")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
