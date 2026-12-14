"""Compare successive annual incentive designs, with both filings present before the run."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

from stated import RecordStore
import benchmark
import incentives

ROLES = incentives.DEFINITION["categories"]
DEFINITION = dict(key="relative_tsr_transition", type="category",
                  categories=[f"{a}_to_{b}" for a in ROLES for b in ROLES], instructions="""
Compare the two newest DEF 14A filings by publication date. Determine the role of relative TSR
separately in each proxy using the rule below. Return the older role followed by _to_ and the newer
role, including when identical. If either filing or role is missing, return null. Cite the terms in
both filings. Explain each year's determination briefly. Set period to the two fiscal labels, older
first, separated by a slash. A modifier announced for a future grant does not apply to earlier awards.

""".lstrip() + incentives.GRANT_RULE)


def cases():
    current = {r["filing"].split("/")[0]: r for h in (False, True) for r in incentives.cases(h, reviewed=True)}
    earlier = defaultdict(list)
    with Path(__file__).with_name("earlier.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            earlier[row["filing"].split("/")[0]].append(row)
    return [rows + [current[cik]] for cik, rows in earlier.items()]


def prepare(folder, groups, single=False, fetch=benchmark.download):
    definition = incentives.DEFINITION if single else DEFINITION
    benchmark.prepare_groups(folder, groups, definition, fetch, every="quarter", start="2024-06-30")


def transition(older, newer):
    return f"{older}_to_{newer}" if older and newer else None


def score(folder, groups, single=False, subset=False):
    subjects = (folder / "subjects.txt").read_text(encoding="utf-8").splitlines()
    if len(subjects) != len(set(subjects)) or len(subjects) != len(groups):
        raise ValueError("expected one distinct subject per company")
    definition = incentives.DEFINITION if single else DEFINITION
    key = definition["key"]
    results = []
    for year in (2025, 2026):
        day = f"{year}-06-30"
        previous = f"{year - 1}-06-30"
        with RecordStore(folder / "trial.sqlite", as_of=day, read_only=True) as db:
            feature = db.read_feature(key)
            if (feature.instructions != definition["instructions"] or feature.type != "category"
                    or feature.categories != tuple(definition["categories"])
                    or (feature.every, feature.start) != ("quarter", "2024-06-30")):
                raise ValueError("the trial used a different definition")
            for i, (subject, rows) in enumerate(zip(subjects, groups, strict=True)):
                if subset and i not in (0, 1, 2, 5, 9, 11):
                    continue
                pair = rows[:2] if year == 2025 else rows[1:]
                sources = db.sources_about(subject, limit=2).records[::-1]
                spans = {}
                for source, row in zip(sources, pair, strict=True):
                    if (db.source_fingerprint(source.id)[0] != row["sha256"]
                            or source.attributes["published"] != row["published"]):
                        raise ValueError(f"unexpected source at {day} for {rows[-1]['company']}")
                    spans[source.id] = []
                values = db.feature_values(key, entity_id=subject).values
                if len({v["date"] for v in values}) != len(values):
                    raise ValueError("multiple readings on the same date")
                observed = []
                for cutoff in ([previous, day] if single else [day]):
                    if db.pending_work(key, [subject], start=cutoff, end=cutoff).total:
                        break
                    v = max((v for v in values if v["date"] <= cutoff), key=lambda v: v["date"])
                    observed.append(v)
                    for c in v["evidence"]:
                        source_id, start, end = c["source_id"], c["start_byte"], c["end_byte"]
                        if db.read_source_text(source_id, start_byte=start, end_byte=end) != c["quote"]:
                            raise ValueError("citation text mismatch")
                        if source_id in spans:
                            spans[source_id].append((start, end))
                complete = len(observed) == (2 if single else 1)
                actual = None
                if complete:
                    actual = transition(*(v["value"] for v in observed)) if single else observed[0]["value"]
                expected = transition(*(r["expected"] for r in pair))
                status = benchmark.classify(expected, actual) if complete else "pending"
                covered = [benchmark.covers(int(r["start"]), int(r["end"]), spans[s.id])
                           for s, r in zip(sources, pair, strict=True)]
                group = ("unknown" if not expected else
                         "stable" if pair[0]["expected"] == pair[1]["expected"] else "changed")
                results.append(dict(company=rows[-1]["company"], cutoff=day, expected=expected, actual=actual,
                                    status=status, group=group, both_cited=all(spans.values()), covered=covered,
                                    filings=[r["filing"] for r in pair], citations=list(spans.values()),
                                    readings=[v["value"] for v in observed], periods=[v["period"] for v in observed],
                                    texts=[v["text"] for v in observed]))
    return dict(counts=Counter(r["status"] for r in results),
                by_group={g: Counter(r["status"] for r in results if r["group"] == g)
                          for g in ("changed", "stable", "unknown")},
                false_changes=sum(r["group"] != "changed" and r["actual"] is not None
                                  and len(set(r["actual"].split("_to_"))) == 2 for r in results),
                with_both=sum(r["actual"] is not None and r["both_cited"] for r in results),
                exact_with_both_ranges=sum(r["status"] == "exact" and all(r["covered"]) for r in results),
                results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--single", action="store_true", help="Compare two independent single-proxy readings.")
    parser.add_argument("--subset", action="store_true", help="Score the six-company comparison.")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.folder, cases(), args.single)
    else:
        print(json.dumps(score(args.folder, cases(), args.single, args.subset), indent=2))
