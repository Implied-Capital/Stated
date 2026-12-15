"""Compare filing searches on a reviewed sample and measure their cost on a random one."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

import assess
import calibrate
import design
import panel
import trial


METHODS = ("lexical", "dense", "hybrid")


def cohort(sample):
    """Derive both denominators before examining the results, including every skipped filing."""
    _, held = calibrate.split(panel.frozen(sample))
    filings = {row["filing"]: row for row in held if "filing" in row}
    measured = {r["filing"] for r in calibrate.select(filings.values(), "test", 96)}
    expected = {}
    for topic in assess.PANELS:
        refs = {r["filing"]: r for r in assess.references(topic) if r["filing"] in filings}
        for path in measured | refs.keys():
            row, ref = filings[path], refs.get(path)
            if ref and ref["sha256"] != row["sha256"]:
                raise ValueError("reference and source differ")
            expected[topic, path] = row, ref, path in measured
    return expected


def covers(ranges, ref):
    """A marked passage can straddle adjacent citation windows in the same RSE segment."""
    position = int(ref["start"])
    for start, end in sorted(ranges):
        if start <= position < end:
            position = end
    return position >= int(ref["end"])


def check(result, body):
    ranges, cited, status = result["ranges"], result["citations"], result["status"]
    if status not in ("yes", "other", "uncertain", "no_match") or bool(ranges) == (status == "no_match"):
        raise ValueError("invalid reading or skip")
    if status in ("yes", "other") and not cited:
        raise ValueError("missing citation")
    previous = -1
    for a, b in ranges:
        if type(a) is not int or type(b) is not int or not previous < a < b <= len(body):
            raise ValueError("invalid or unordered passage")
        text = body[a:b].decode()
        if not text.strip() or len(text) > 2000:
            raise ValueError("invalid passage text")
        previous = a
    for a, b in cited:
        if (type(a) is not int or type(b) is not int or not any(x <= a < b <= y for x, y in ranges)
                or not body[a:b].decode().strip()):
            raise ValueError("citation outside supplied text")
    for field in ("reader_usd", "reader_seconds", "search_usd", "search_seconds"):
        value = result[field]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("invalid usage")
    for field in ("calls", "context_tokens"):
        if type(result[field]) is not int or result[field] < 0 or bool(result[field]) != bool(ranges):
            raise ValueError("inconsistent reading count")
    if not ranges and (result["reader_usd"] or result["reader_seconds"]):
        raise ValueError("reader charges on a skip")


def count(totals, result, ref, measured):
    status = result["status"]
    if measured:
        totals["observations"] += 1
        totals["sent"] += status != "no_match"
        totals["decided"] += status in ("yes", "other")
        totals["positive_calls"] += status == "yes"
        for field in ("calls", "context_tokens", "reader_usd", "reader_seconds", "search_usd", "search_seconds"):
            totals[field] += result[field]
    if ref:
        label = ref["reference"]
        totals["reviewed"] += 1
        if label in ("yes", "other"):
            totals["clear"] += 1
            totals["agreed"] += label == status
            totals["clear_decided"] += status in ("yes", "other")
        if label == "yes":
            totals["positives"] += 1
            totals["shown"] += covers(result["ranges"], ref)
            totals["identified"] += status == "yes"
            totals["cited"] += status == "yes" and covers(result["citations"], ref)
        if label == "other":
            totals["other"] += 1
            totals["other_flagged"] += status == "yes"


def compare(sample, records):
    expected = cohort(sample)
    plans = {}
    for topic in assess.PANELS:
        data = (assess.HERE / f"{topic}.json").read_bytes()
        plans[topic] = sha256(data).hexdigest(), design.compile_plan(json.loads(data)["plan"])
    results = defaultdict(lambda: defaultdict(Counter))
    for record in records:
        topic, path = record["topic"], record["filing"]
        item = expected.pop((topic, path), None)
        if item is None or set(record["methods"]) != set(METHODS):
            raise ValueError("unexpected, duplicate or unpaired observation")
        row, ref, measured = item
        digest, anchors = plans[topic]
        if (record["recipe"] != digest or record["sha256"] != row["sha256"]
                or record["cutoff"] != row["cutoff"] or row["published"][:10] > row["cutoff"]):
            raise ValueError("different recipe, filing or cutoff")
        body = trial.source(sample, row)
        text = body.decode()
        baseline = panel.windows(text, design.positions(text, anchors), limit=8)
        if [list(pair) for pair in baseline] != record["methods"]["lexical"]["ranges"]:
            raise ValueError("different lexical baseline")
        for method, result in record["methods"].items():
            check(result, body)
            for group in ("all", topic):
                count(results[group][method], result, ref, measured)
    if expected:
        raise ValueError("incomplete filing comparison")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("observations", type=Path)
    args = parser.parse_args()
    with args.observations.open(encoding="utf-8") as stream:
        print(json.dumps(compare(args.sample, map(json.loads, stream)), indent=2, sort_keys=True))
