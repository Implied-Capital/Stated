"""Score the source bytes in a delivered context against FinanceBench table annotations."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re


def page_bytes(text):
    """One page of pdftotext -layout, without its form feed."""
    lines = (re.sub(r"\s{2,}", "  ", line.strip()) for line in text.splitlines())
    return "\n".join(line for line in lines if line).encode("utf-8")


def span(document, page, raw, start, end):
    """Record a page-local slice of source text included in the reader input."""
    if not 0 <= start < end <= len(raw):
        raise ValueError("slice outside source page")
    raw[start:end].decode("utf-8")
    return [document, page, hashlib.sha256(raw).hexdigest(), start, end]


def annotations():
    questions = defaultdict(dict)
    with Path(__file__).with_name("financebench.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            fields = {}
            for key in ("headers", "inputs"):
                fields[key] = [tuple(map(int, pair.split("-"))) for pair in row[key].split()]
            page = row["document"], int(row["pdf_page"])
            questions[row["question_id"]][page] = (row["sha256"], int(row["bytes"]), fields)
    return dict(questions)


def union(ranges):
    """Coalesce overlapping and touching half-open intervals, keeping every gap."""
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def score(pages, spans):
    found = defaultdict(list)
    for doc, page, digest, start, end in spans:
        if (not isinstance(doc, str) or not doc or type(page) is not int or page < 1
                or type(start) is not int or type(end) is not int or not 0 <= start < end
                or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("invalid source span")
        key = doc, page
        if key in pages:
            expected, size, _ = pages[key]
            if digest != expected or end > size:
                raise ValueError(f"source page mismatch for {doc} p. {page}")
            found[key].append((start, end))

    touched = len(found) == len(pages)
    missing = []
    for (doc, page), (_, _, fields) in pages.items():
        ranges = union(found[doc, page])
        for name, targets in fields.items():
            for a, b in targets:
                if not any(start <= a and b <= end for start, end in ranges):
                    missing.append([doc, page, name, a, b])
    return dict(all_pages=touched, complete=not missing, missing=missing)


def evaluate(questions, runs, budget):
    if type(budget) is not int or budget <= 0:
        raise ValueError("expected a positive context budget")
    results = {}
    for run in runs:
        key = run["question_id"]
        if key not in questions or key in results:
            raise ValueError(f"unexpected or duplicate question {key}")
        tokens = run["tokens"]
        if type(tokens) is not int or not 0 <= tokens <= budget or (run["spans"] and not tokens):
            raise ValueError(f"invalid token count or over budget for {key}")
        results[key] = dict(tokens=tokens, **score(questions[key], run["spans"]))
    if results.keys() != questions.keys() or not results:
        raise ValueError("expected one context per question, including empty results")
    return dict(questions=len(results), tokens=sum(r["tokens"] for r in results.values()),
                all_pages=sum(r["all_pages"] for r in results.values()),
                complete=sum(r["complete"] for r in results.values()), results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contexts", type=Path, help="one JSON record per question")
    parser.add_argument("--budget", type=int, required=True, help="maximum context tokens per question")
    args = parser.parse_args()
    with args.contexts.open(encoding="utf-8") as f:
        print(json.dumps(evaluate(annotations(), map(json.loads, f), args.budget), indent=2))
