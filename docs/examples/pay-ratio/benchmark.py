"""Prepare and score one CEO pay ratio reading per proxy. Neither step calls a model."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
from urllib.request import urlopen

from stated import RecordStore

DAY = "2026-11-30"
KEY = "ceo_pay_ratio"
INSTRUCTIONS = """Report the primary disclosed CEO to median employee annual total compensation ratio for the
issuer for the latest completed fiscal year. Give the CEO multiple as printed, preserving decimals. Use the
issuer's main workforce disclosure. Exclude supplemental, alternative, subgroup and subsidiary ratios.
If shown as 1 to N and the CEO earns more, report N. Do not compute a missing ratio from dollar amounts.
If there is no explicit ratio, or there are separate co-CEO ratios without one primary figure, return null.
Cite the passage containing the ratio or explaining why it is unavailable. Set period to FY followed by the
year if known. Keep the explanation to one short sentence."""


DEFINITION = dict(key=KEY, type="number", units="times", min=0, instructions=INSTRUCTIONS)


def cases(holdout=False):
    path = Path(__file__).with_name("holdout.csv" if holdout else "cases.csv")
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def download(filing):
    with urlopen(f"https://data.statedlabs.com/edgar/data/{filing}.md", timeout=30) as response:
        return response.read()


def prepare(folder, fetch=download, *, holdout=False):
    prepare_trial(folder, cases(holdout), DEFINITION, fetch)


def prepare_trial(folder, rows, definition, fetch=download):
    """Put the feature and filings in a fresh database. Keep labels and offsets out."""
    prepare_groups(folder, [[row] for row in rows], definition, fetch, every="month", start=DAY)


def prepare_groups(folder, groups, definition, fetch, *, every, start):
    """Load all dated filings for each subject before the first cutoff is read."""
    folder.mkdir()
    subjects = []
    with RecordStore(folder / "trial.sqlite", layer="pay-ratio-example") as db:
        db.define_feature(**definition, author_id="example")
        db.schedule_feature(definition["key"], every=every, start=start)
        for rows in groups:
            cik = rows[-1]["filing"].split("/")[0].zfill(10)
            company = db.create("Entity", text=rows[-1]["company"], author_id="example", attributes={"cik": cik})
            for row in rows:
                filing = row["filing"]
                if filing.split("/")[0].zfill(10) != cik:
                    raise ValueError("a filing belongs to another issuer")
                body = fetch(filing)
                if sha256(body).hexdigest() != row["sha256"]:
                    raise ValueError(f"Markdown changed for {filing}")
                doc = db.ingest_source(description=f"{company.text} DEF 14A", document_text=body.decode(),
                                       attributes={"published": row["published"], "form": "DEF 14A",
                                                   "url": f"https://www.sec.gov/Archives/edgar/data/{filing}"},
                                       author_id="example")
                db.create_link(doc.id, company.id, "about", author_id="example")
                db.chunk_source(doc.id)
            subjects.append(company.id)
    (folder / "subjects.txt").write_text("\n".join(subjects) + "\n", encoding="utf-8")


def classify(expected, actual):
    if expected is None:
        return "correct_unknown" if actual is None else "false_positive"
    if actual is None:
        return "abstained"
    if actual == expected:
        return "exact"
    return "wrong_category" if isinstance(expected, str) else "wrong_number"


def covers(start, end, citations):
    """Adjacent citations can cover a reference split across two passages."""
    for left, right in sorted(citations):
        if left > start:
            return False
        start = max(start, right)
        if start >= end:
            return True
    return False


def score(folder, *, holdout=False):
    """Count each reference once, even if the run stopped before reaching it."""
    return score_trial(folder, cases(holdout), DEFINITION)


def score_trial(folder, rows, definition):
    key = definition["key"]
    subjects = (folder / "subjects.txt").read_text(encoding="utf-8").splitlines()
    if len(set(subjects)) != len(rows) or len(subjects) != len(rows):
        raise ValueError("expected a distinct subject for each filing")
    results = []
    with RecordStore(folder / "trial.sqlite", as_of=DAY, read_only=True) as db:
        feature = db.read_feature(key)
        if feature.instructions != definition["instructions"] or feature.type != definition["type"]:
            raise ValueError("the trial used different instructions")
        if feature.type == "category" and tuple(definition["categories"]) != feature.categories:
            raise ValueError("the trial used different categories")
        page = db.feature_values(key, start=DAY, end=DAY, limit=1000)
        values = {v["entity_id"]: v for v in page.values}
        if page.has_more or len(values) != len(page.values) or values.keys() - set(subjects):
            raise ValueError("unexpected or duplicate readings")
        for row, subject in zip(rows, subjects, strict=True):
            source, = db.sources_about(subject).records
            if db.source_fingerprint(source.id)[0] != row["sha256"] or source.attributes["published"] != row["published"]:
                raise ValueError(f"wrong source for {row['company']}")
            expected = row["expected"] or None
            if expected is not None and feature.type == "number":
                expected = float(expected)
            v = values.get(subject)
            actual = v["value"] if v else None
            status = classify(expected, actual) if v else "pending"
            spans = []
            for citation in v["evidence"] if v else ():
                start, end = citation["start_byte"], citation["end_byte"]
                if citation["source_id"] != source.id or citation["quote"] != db.read_source_text(
                        source.id, start_byte=start, end_byte=end):
                    raise ValueError(f"citation mismatch for {row['company']}")
                spans.append((start, end))
            cited = covers(int(row["start"]), int(row["end"]), spans) if row["start"] else None
            results.append(dict(company=row["company"], filing=row["filing"], expected=expected,
                                actual=actual, status=status, reference_cited=cited,
                                period=v["period"] if v else None, citations=spans))
    return {"total": len(results), "counts": Counter(r["status"] for r in results),
            "exact_with_reference": sum(r["status"] == "exact" and r["reference_cited"] is True for r in results),
            "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--holdout", action="store_true", help="Use the second sample of 150 companies.")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.folder, holdout=args.holdout)
    else:
        print(json.dumps(score(args.folder, holdout=args.holdout), indent=2))
