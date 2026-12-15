"""Apply a generated disclosure definition to the inventory study's filing sample."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import partial
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time

from stated.harness import ClaudeCode
import design
import panel


ITEM = re.compile(rb"(?im)^#{1,6}[ \t]*(?:\*{1,2})?item\s+(\d+[ab]?)\b[^\n]*")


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


def source(sample, row):
    body = gzip.decompress(panel.cached(sample, row).read_bytes())
    if sha256(body).hexdigest() != row["sha256"]:
        raise ValueError("different source from the frozen sample")
    return body


def screen_row(row, *, sample, anchors, discussion=False):
    if "filing" not in row:
        return row
    body = source(sample, row)
    text = body.decode()
    hits = design.positions(text, anchors)
    spans = panel.windows(text, hits, limit=None if discussion else 8)
    if discussion:
        spans = sorted(discussion_first(body, row["form"], spans)[:8])
    return dict(row, hits=len(hits), ranges=spans, stratum="hit" if hits else "skip")


def screen(sample, output, recipe, key):
    anchors = design.compile_plan(recipe["plan"])
    rows = panel.frozen(sample)
    output.mkdir()
    began = time.monotonic()
    with ProcessPoolExecutor(6) as pool:
        scan = partial(screen_row, sample=sample, anchors=anchors, discussion=recipe.get("discussion", False))
        screened = list(pool.map(scan, rows, chunksize=25))
    elapsed = time.monotonic() - began
    contents = json.dumps(dict(key=key, recipe=recipe, rows=screened)).encode()
    (output / "inputs.json").write_bytes(contents)
    result = dict(sha256=sha256(contents).hexdigest(), seconds=elapsed,
                  candidates=sum(bool(r.get("ranges")) for r in screened))
    (output / "screen.json").write_text(json.dumps(result), encoding="utf-8")
    return result


def load(output):
    inputs = (output / "inputs.json").read_bytes()
    digest = json.loads((output / "screen.json").read_text(encoding="utf-8"))["sha256"]
    if sha256(inputs).hexdigest() != digest:
        raise ValueError("screen or instructions changed")
    data = json.loads(inputs)
    definition = dict(key=data["key"], type="category", categories=["yes", "other"],
                      instructions=data["recipe"]["plan"]["instructions"])
    return digest, definition, data["rows"]


def parts(rows, count):
    # Put the longest subjects first. Never split a subject across databases.
    groups = {}
    work = Counter()
    for row in rows:
        groups.setdefault(row["cik"], []).append(row)
        work[row["cik"]] += bool(row.get("ranges"))
    if count < 1 or len(groups) % count:
        raise ValueError("parts must divide the issuer count")
    subjects = sorted(groups, key=work.get, reverse=True)
    size = len(groups) // count
    for start in range(0, len(groups), size):
        yield [r for cik in subjects[start:start + size] for r in groups[cik]]


def read(sample, output, harness, workers, count):
    digest, definition, rows = load(output)
    result = []
    for index, subset in enumerate(parts(rows, count)):
        directory = output / str(index)
        pin = directory / "inputs.sha256"
        expected = f"{digest} {count} {index}"
        if not directory.exists():
            panel.build(output, str(index), subset, definition, sample=sample)
            pin.write_text(expected, encoding="utf-8")
        if pin.read_text(encoding="utf-8") != expected:
            raise ValueError("cannot resume with a different screen or part count")
        if panel.run(directory, harness, workers, definition["key"]):
            raise SystemExit("unfinished dates, run read again to resume")
        data = list(panel.export(directory, subset, definition))
        if len(data) != len(subset) or any(r["status"] in ("pending", "unavailable") for r in data):
            raise ValueError("incomplete panel")
        result.extend(data)
    with (output / "panel.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(result[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("screen")
    prepare.add_argument("sample", type=Path)
    prepare.add_argument("output", type=Path)
    prepare.add_argument("recipe", type=Path)
    prepare.add_argument("--key", default="reported_event")
    run = commands.add_parser("read")
    run.add_argument("sample", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("--workers", type=int, default=16)
    run.add_argument("--parts", type=int, default=1)
    args = parser.parse_args()
    if args.command == "screen":
        config = json.loads(args.recipe.read_text(encoding="utf-8"))
        print(json.dumps(screen(args.sample, args.output, config, args.key)))
    else:
        os.environ["ANTHROPIC_MODEL"] = "claude-haiku-5-5"
        read(args.sample, args.output, ClaudeCode(), args.workers, args.parts)
