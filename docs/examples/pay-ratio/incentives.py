"""Read the role of relative total shareholder return in regular executive equity grants."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

import benchmark

KEY = "relative_tsr_role"
DEFINITION = dict(key=KEY, type="category", categories=["component", "modifier", "neither"], instructions="""
Classify how total shareholder return relative to peers or an index (relative TSR) determines the size
or vesting of regular annual long-term equity grants to named executives for the latest completed
fiscal year covered by this proxy. Follow the issuer's fiscal label. Include a formula setting the
size of that year's grant based on earlier performance.

Use component if relative TSR independently earns an award or has a weight or tranche of its own.
Otherwise use modifier if relative TSR changes the payout earned on other metrics, including a cap,
gate or multiplier. Use neither only when the actual grant design is clear and has no such link.
Examples include service-only vesting, ordinary options, absolute TSR alone or other metrics only.
Return null if the regular design is missing, ambiguous or there was no regular annual program.

Exclude one-off awards, annual cash incentives, older grants paying out this year, next year's
changes, discretionary comparisons and Pay Versus Performance tables. Cite the grant year and terms.
State the decisive mechanism in one sentence. Set period to FY followed by the fiscal year if known.
""".strip())


PERIOD_CHECK = """First determine the last fiscal year completed by publication. When the plan has the
same year label as publication, require evidence that the fiscal year already ended, such as a
fiscal year-end date or a retrospective account of completed performance. A plan for the ongoing
year alone is insufficient. A grant made later expressly for the completed year qualifies. A grant
to one new hire alone cannot establish a regular annual program. Return null if uncertain."""

CHECKED = DEFINITION | {"instructions": DEFINITION["instructions"] + "\n\n" + PERIOD_CHECK}


def labels(name):
    with Path(__file__).with_name(name).open(encoding="utf-8", newline="") as f:
        return {r["filing"]: r for r in csv.DictReader(f)}


def cases(holdout=False, *, reviewed=False):
    """Reuse only the filing metadata from the pay ratio study. Labels override all three reference fields."""
    roles = labels("roles.csv")
    if reviewed:
        for filing, correction in labels("review.csv").items():
            roles[filing].update(correction)
    return [row | roles[row["filing"]] for row in benchmark.cases(holdout) if row["filing"] in roles]


def score(folder, rows, definition=DEFINITION):
    report = benchmark.score_trial(folder, rows, definition)
    for result, row in zip(report["results"], rows, strict=True):
        result["sample"] = row["sample"]
    report["by_sample"] = {sample: Counter(r["status"] for r in report["results"] if r["sample"] == sample)
                           for sample in ("base", "challenge")}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--holdout", action="store_true", help="Use the second group of 30 issuers.")
    parser.add_argument("--reviewed", action="store_true", help="Apply the two post-run reference corrections.")
    parser.add_argument("--check-period", action="store_true", help="Use the follow-up instructions.")
    args = parser.parse_args()
    definition = CHECKED if args.check_period else DEFINITION
    rows = cases(args.holdout, reviewed=args.reviewed)
    if args.action == "prepare":
        benchmark.prepare_trial(args.folder, rows, definition)
    else:
        print(json.dumps(score(args.folder, rows, definition), indent=2))
