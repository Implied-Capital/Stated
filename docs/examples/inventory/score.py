"""Compare the inventory study exports with the frozen audit and each other."""

from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def validate(rows, plan, positive="headwind"):
    if len(rows) != len(plan):
        raise ValueError("incomplete export")
    indicators = {positive: "1", "other": "0", "uncertain": "", "no_report": "", "no_match": "0"}
    for r, p in zip(rows, plan):
        fields = ("cik", "cutoff", "period", "form", "published", "filing", "sha256", "stratum", "hits")
        if any(r[k] != str(p.get(k, "")) for k in fields):
            raise ValueError("different inputs or row order")
        status = r["status"]
        if p.get("ranges"):
            allowed = (positive, "other", "uncertain")
        else:
            allowed = ("no_match",) if "filing" in p else ("no_report",)
        if status not in allowed or indicators[status] != r["indicator"]:
            raise ValueError("invalid status or indicator")
        spans = json.loads(r["citations"])
        if (status in (positive, "other") and not spans) or any(s not in p.get("ranges", []) for s in spans):
            raise ValueError("missing or unexpected citations")


def sample(plan):
    for group, n in (("hit", 80), ("near", 40), ("background", 40)):
        names = [p["filing"] for p in plan if p.get("stratum") == group]
        yield from sorted(names, key=lambda f: sha256(f.encode()).digest())[:n]


def check(plan, rows, audit, repeat):
    validate(rows, plan)
    validate(repeat, plan[:1000])
    if [r["filing"] for r in audit] != list(sample(plan)):
        raise ValueError("audit sample changed")
    reports = {r["filing"]: r for r in rows if r["filing"]}
    comparisons = defaultdict(Counter)
    overlap = Counter()
    for ref in audit:
        r = reports[ref["filing"]]
        if r["sha256"] != ref["sha256"] or r["stratum"] != ref["stratum"]:
            raise ValueError("different audit source or screen")
        comparisons[r["stratum"] + "/" + ref["reference"]][r["status"]] += 1
        if ref["reference"] == "headwind" and r["status"] == "headwind":
            overlap["positive_matches"] += 1
            start, end = int(ref["start"]), int(ref["end"])
            overlap["with_reference"] += any(a <= start < end <= b for a, b in json.loads(r["citations"]))
    stability = Counter(a["status"] + "/" + b["status"] for a, b in zip(rows, repeat) if a["stratum"] == "hit")
    return dict(counts=Counter(r["status"] for r in rows),
                issuers_flagged=len({r["cik"] for r in rows if r["status"] == "headwind"}),
                audit=comparisons, evidence=overlap, repeat=stability)


def usage(directory):
    runs = [json.loads(line) for line in (directory / "summary.jsonl").read_text().splitlines()]
    if not runs or runs[-1]["remaining"]:
        raise ValueError("unfinished trial")
    fields = ("calls", "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
              "output_tokens", "total_cost_usd", "usage_limits", "failed_calls")
    totals = {}
    for k in fields:
        counts = [run["usage"].get(k) for run in runs]
        totals[k] = None if None in counts else sum(counts)
    totals["seconds"] = sum(run["elapsed"] for run in runs)
    totals["models"] = sorted({m for run in runs for m in run["usage"]["models"]})
    return totals


if __name__ == "__main__":
    from panel import frozen

    folder = Path(sys.argv[1])
    result = check(frozen(folder), read(folder / "main/panel.csv"), read(Path(__file__).with_name("audit.csv")),
                   read(folder / "repeat/panel.csv"))
    result["usage"] = {name: usage(folder / name) for name in ("main", "repeat")}
    print(json.dumps(result, indent=2, sort_keys=True))
