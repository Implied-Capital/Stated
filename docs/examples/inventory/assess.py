"""Score a generated filing panel against fixed review cases. No model calls."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

import score
import trial


HERE = Path(__file__).parent
PANELS = {
    "destocking": "cf6e3d1ef02b1db1eb272af62ec043c2af21820d427a2672f678402a229903f9",
    "delays": "033bebaec44ad7712784c0b07f1133abd1d15264c2a3547afcb549b8b87a4a37",
    "pricing": "994be60d90728fe8b6434b8268db2b2072358e70464044c8e06f990b0f2018a1",
    "labor": "e7cd5ad5430094549ea80c0644c1d0a1080488b46888a90cf088fc0265cfb7bc",
    "demand": "81c893d148a095ccfaf3f5527186b2fc0ee71da7372c009f9cb885b2e0e6025d",
}
PRIOR = "820318/000082031825000014/iivi-20250630.htm"
ITEM = re.compile(rb"(?im)^#{1,6}[ \t]*(?:\*{1,2})?item\s+(\d+[ab]?)\b[^\n]*")


def references(topic):
    if topic == "destocking":
        for row in score.read(HERE / "audit.csv"):
            label = row["reference"]
            if row["filing"] == PRIOR:
                label = "other"
            label = {"headwind": "yes", "uncertain": "unsure"}.get(label, label)
            yield dict(row, sample=row["stratum"], reference=label)
    else:
        yield from (r for r in score.read(HERE / "review.csv") if r["topic"] == topic)


def contains(spans, ref):
    return any(a <= int(ref["start"]) < int(ref["end"]) <= b for a, b in spans)


def measure(plan, rows, cases):
    score.validate(rows, plan, positive="yes")
    by_path = {r["filing"]: (p, r) for p, r in zip(plan, rows) if r["filing"]}
    totals = Counter()
    outcomes = Counter()
    for ref in cases:
        p, r = by_path[ref["filing"]]
        if ref["sha256"] != p["sha256"]:
            raise ValueError("different source from reviewed filing")
        label, status = ref["reference"], r["status"]
        outcomes[ref["sample"] + "/" + label + "/" + status] += 1
        if label == "yes":
            totals["positives"] += 1
            totals["selected"] += bool(p["ranges"])
            totals["in_passages"] += contains(p["ranges"], ref)
            totals["identified"] += status == "yes"
            totals["cited"] += status == "yes" and contains(json.loads(r["citations"]), ref)
        if label in ("yes", "other") and p["ranges"]:
            totals["clear_selected"] += 1
            totals["agreed"] += status == label
            totals["abstained"] += status == "uncertain"
    return dict(status=Counter(r["status"] for r in rows), review=totals, comparisons=outcomes)


def discussion_first(body, form, spans):
    """Keep filing order within each group, using the midpoint of each byte range."""
    number = b"7" if form == "10-K" else b"2"
    headings = list(ITEM.finditer(body))
    sections = []
    for i, heading in enumerate(headings):
        if heading[1] == number and b"discuss" in heading[0].lower():
            end = headings[i + 1].start() if i + 1 < len(headings) else len(body)
            sections.append((heading.start(), end))
    return sorted(spans, key=lambda span: not any(a <= sum(span) / 2 < b for a, b in sections))


def diagnose(sample, plan, recipe, cases):
    """Reorder the same matches on positive references without rerunning the reader."""
    anchors = trial.design.compile_plan(recipe)
    by_path = {p["filing"]: p for p in plan if "filing" in p}
    totals = Counter()
    for ref in cases:
        if ref["reference"] != "yes":
            continue
        p = by_path[ref["filing"]]
        body = gzip.decompress(trial.panel.cached(sample, p).read_bytes())
        if sha256(body).hexdigest() != ref["sha256"]:
            raise ValueError("different source from reviewed filing")
        text = body.decode()
        hits = trial.design.positions(text, anchors)
        spans = trial.panel.windows(text, hits, limit=None)
        if [list(s) for s in spans[:8]] != p["ranges"]:
            raise ValueError("different matches from the original screen")
        ordered = discussion_first(body, p["form"], spans)
        totals["all_matches"] += contains(spans, ref)
        for n in (4, 8):
            totals[f"first_{n}"] += contains(spans[:n], ref)
            totals[f"discussion_{n}"] += contains(ordered[:n], ref)
    return totals


def assess(topic, folder, parts, sample=None):
    _, definition, plan = trial.load(folder)
    if sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest() != PANELS[topic]:
        raise ValueError("the sample or selected passages changed")
    frozen = json.loads((HERE / f"{topic}.json").read_text(encoding="utf-8"))
    if definition["instructions"] != frozen["plan"]["instructions"]:
        raise ValueError("use the original reading definition")
    rows = score.read(folder / "panel.csv")
    ordered = [r for group in trial.parts(plan, parts) for r in group]
    cases = list(references(topic))
    result = measure(ordered, rows, cases)
    result["usage"] = [score.usage(folder / str(i)) for i in range(parts)]
    if sample is not None:
        result["passage_coverage"] = diagnose(sample, plan, frozen["plan"], cases)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", choices=PANELS)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--parts", type=int, default=1)
    parser.add_argument("--sample", type=Path, help="use cached filings to compare passage orders")
    args = parser.parse_args()
    print(json.dumps(assess(args.topic, args.folder, args.parts, args.sample), indent=2, sort_keys=True))
