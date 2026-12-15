"""Compare a revised filing screen to its frozen baseline on separate issuers."""

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path

from stated.harness import ClaudeCode
import assess
import calibrate
import score
import trial


def cohorts(rows, cases):
    _, held = calibrate.split(rows)
    reports = {r["filing"]: r for r in held if "filing" in r}
    usage = {r["filing"] for r in calibrate.select(reports.values(), "test", 512)}
    refs = [r for r in cases if r["filing"] in reports]
    union = usage.union(r["filing"] for r in refs)
    return list(reports.values()), usage, refs, [reports[k] for k in sorted(union)]


def charges(folder, parts, reports):
    """Match usage by company and cutoff, including any retries."""
    days = {(r["cik"], r["cutoff"]): r["filing"] for r in reports if r["ranges"]}
    paid = Counter()
    calls = 0
    for i in range(parts):
        directory = folder / str(i)
        ids = json.loads((directory / "ids.json").read_text(encoding="utf-8"))
        ciks = {v: k for k, v in ids["subjects"].items()}
        with (directory / "readings.jsonl").open(encoding="utf-8") as log:
            for entry in map(json.loads, log):
                filing = days.get((ciks[entry["subject_id"]], entry["date"]))
                if filing:
                    for call in entry["calls"]:
                        if call.get("total_cost_usd") is None:
                            raise ValueError("missing reading cost")
                        calls += 1
                        paid[filing] += call["total_cost_usd"]
    if set(paid) != set(days.values()):
        raise ValueError("incomplete reading charges")
    return dict(calls=calls, usd=sum(paid.values()))


def metrics(folder, parts, reports, usage, refs, sample, answers):
    measured = [p for p in sample if p["filing"] in usage]
    counts = Counter(a["status"] for p, a in zip(sample, answers) if p["filing"] in usage)
    return dict(reports=len(reports), candidates=sum(bool(r["ranges"]) for r in reports),
                review=assess.measure(sample, answers, refs), measured=charges(folder, parts, measured),
                measured_status=counts, sample=charges(folder, parts, sample))


def evaluate(topic, sample, baseline, parts, recipe, out, workers):
    # Verify the matching baseline before incurring charges.
    assess.assess(topic, baseline, parts)
    _, definition, original = trial.load(baseline)
    initial = json.loads((assess.HERE / f"{topic}.json").read_text(encoding="utf-8"))
    if recipe["question"] != initial["question"]:
        raise ValueError("different measurement question")
    refs = list(assess.references(topic))
    old, usage, cases, control = cohorts(original, refs)
    saved = {r["filing"]: r for r in score.read(baseline / "panel.csv") if r["filing"]}
    before = metrics(baseline, parts, old, usage, cases, control, [saved[r["filing"]] for r in control])
    order = assess.diagnose(sample, old, initial["plan"], cases)
    key = definition["key"]
    out.mkdir(exist_ok=True)
    if not (out / "screen").exists():
        trial.screen(sample, out / "screen", recipe, key)
    _, _, screened = trial.load(out / "screen")
    pinned = json.loads((out / "screen/inputs.json").read_bytes())
    if pinned["recipe"] != recipe or pinned["key"] != key:
        raise ValueError("different frozen revision")
    new, check, revised_cases, treatment = cohorts(screened, refs)
    def sources(rows):
        return [(r["cik"], r["cutoff"], r["filing"], r["sha256"]) for r in rows]

    if check != usage or cases != revised_cases or sources(old) != sources(new) or sources(control) != sources(treatment):
        raise ValueError("different holdout samples")
    answers, spent = calibrate.read(sample, out / "read", key, recipe, treatment, ClaudeCode(), workers)
    after = metrics(out / "read", 1, new, usage, cases, treatment, answers)
    if (after["sample"]["calls"] != spent["calls"]
            or not math.isclose(after["sample"]["usd"], spent["total_cost_usd"])):
        raise ValueError("holdout readings do not match the usage summary")
    result = dict(before=before, after=after, order=order, references=len(cases), random_reports=len(usage),
                  execution=spent)
    (out / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", choices=assess.PANELS)
    parser.add_argument("sample", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--parts", type=int, default=1)
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()
    os.environ["ANTHROPIC_MODEL"] = "claude-haiku-5-5"
    frozen = json.loads(args.recipe.read_text(encoding="utf-8"))
    print(json.dumps(evaluate(args.topic, args.sample, args.baseline, args.parts, frozen, args.out, args.workers)))
