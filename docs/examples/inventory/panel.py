"""Measure reported customer inventory drag using the newest 10-K or 10-Q in each calendar quarter."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import asdict
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
from urllib.request import urlopen

from stated import RecordStore
from stated.feature_runs import run_features
from stated.harness import ClaudeCode

KEY = 'customer_inventory_drag'
DEFINITION = dict(key=KEY, type='category', categories=['headwind', 'other'], instructions="""
Does management link lower sales, volumes, shipments, demand or orders in the current reported
quarter, year to date or year to downstream customers running down inventory? Use only the
latest 10-K or 10-Q filed in the calendar quarter. Classify the disclosure, not economic exposure.

Use headwind if any business reports an actual adverse effect from customers, dealers, retailers,
distributors or the channel drawing down stock or ordering less to work off excess stock.
A sales bridge attributing a decline to destocking qualifies even if total sales rose. Include
ongoing drag that eased. Industry destocking qualifies only when linked to this issuer's results.

Use other when the matched language has a clear different meaning, including the issuer's own
inventory, future or hypothetical effects alone, a previous year only, restocking or an explicitly
ended effect confined to a prior period. If current impact, timing or direction cannot be resolved,
return null. A lack of evidence alone cannot establish other. Cite the shortest set of numbered
passages establishing your decision. Explain in one short sentence. Use the period end in the
document title as period, or null if absent.
""".strip())

# Match full text. The first group is independently distinctive. The second needs a nearby buyer.
DIRECT = re.compile(r"\b(?:de[\s-]?stock(?:s|ing|ed)?|de[\s-]?inventor(?:y|ying)|inventory (?:correction|destocking)s?)\b", re.I)
BUYER = re.compile(r"\b(?:customers?|channels?|dealers?|distributors?|retailers?|wholesalers?|downstream|resellers?|OEMs?)\b", re.I)
STOCK = re.compile(r"\b(?:inventor(?:y|ies)|stock levels?)\b", re.I)
DRAW = re.compile(r"\b(?:reduc\w*|draw\w*|deplet\w*|lower\w*|decreas\w*|normaliz\w*|normalis\w*|"
                  r"adjust\w*|correct\w*|rationaliz\w*|work(?:ing|ed)? (?:down|off|through)|burn\w*|unwind\w*)\b", re.I)


def hits(text):
    found = {m.start() for m in DIRECT.finditer(text)}
    for m in STOCK.finditer(text):
        a, b = m.span()
        if DRAW.search(text, max(0, a - 52), b + 52) and BUYER.search(text, max(0, a - 86), b + 86):
            found.add(a)
    return sorted(found)


def windows(text, positions, *, limit=30):
    ranges = []
    for at in positions:
        start, end = max(0, at - 700), min(len(text), at + 750)
        if ranges and end <= ranges[-1][1]:
            continue
        if ranges and end - ranges[-1][0] <= 2000:
            start = ranges.pop()[0]
        ranges.append((start, end))
    return [(len(text[:a].encode()), len(text[:b].encode())) for a, b in ranges[:limit]]


NEAR = re.compile(r'\b(?:stocking|stockpiles?|restock\w*|[a-z]*stocking|excess inventor\w*|inventory (?:build\w*|overhang|excess))\b', re.I)
PLAN = "c4c4c75aa0e92798c96f80bd0f7d934d9c3fefab0c95c5c94bdbfbccb1624c87"
SEC = "https://www.sec.gov/Archives/edgar/data/"


def select(index):
    ordered = sorted(index, key=lambda r: (r["accepted"], r["source"]))
    pool = {r["cik"]: r["company"] for r in ordered if r["form"] == "10-K" and r["accepted"].year == 2020}
    latest = {}
    for r in ordered:
        d = r["accepted"]
        if r["form"] in ("10-K", "10-Q"):
            latest[r["cik"], d.year, (d.month - 1) // 3] = r
    for cik in sorted(pool, key=lambda k: sha256(k.encode()).hexdigest())[:500]:
        for year in range(2021, 2026):
            for q, end in enumerate(("03-31", "06-30", "09-30", "12-31")):
                row = dict(cik=cik, company=pool[cik], cutoff=f"{year}-{end}")
                r = latest.get((cik, year, q))
                if r:
                    row.update(form=r["form"], filing=r["source"].split("/edgar/data/")[1],
                               published=r["accepted"].isoformat().replace("+00:00", "Z"),
                               period=str(r["period"] or ""), chars=r["characters"])
                yield row


def screen(row, body):
    text = body.decode()
    positions = hits(text)
    near = not positions and (NEAR.search(text) or any(
        BUYER.search(text, max(0, m.start() - 350), m.end() + 350) for m in STOCK.finditer(text)))
    return dict(row, sha256=sha256(body).hexdigest(), hits=len(positions), ranges=windows(text, positions),
                stratum="hit" if positions else "near" if near else "background")


def cached(folder, row):
    return folder / "raw" / (row["filing"].split("/")[1] + ".gz")


def frozen(folder):
    rows = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
    if sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest() != PLAN:
        raise ValueError("filings or screen changed from the frozen panel")
    return rows


def prepare(folder, index):
    import pyarrow.parquet as pq

    def fetch(row):
        if "filing" not in row:
            return row
        path = cached(folder, row)
        if not path.exists():
            url = f"https://data.statedlabs.com/edgar/data/{row['filing']}.md"
            for attempt in range(4):
                try:
                    with urlopen(url, timeout=32) as response:
                        body = response.read()
                    break
                except OSError:
                    if attempt == 3:
                        raise
                    time.sleep(1 + 2 * attempt)
            if row["filing"].encode() not in body[:2200]:
                raise ValueError(f"unexpected document for {url}")
            path.write_bytes(gzip.compress(body, compresslevel=2))
        return screen(row, gzip.decompress(path.read_bytes()))

    (folder / "raw").mkdir(exist_ok=True, parents=True)
    table = pq.read_table(index, filters=[("form", "in", ["10-K", "10-Q"])])
    with ThreadPoolExecutor(12) as pool:
        rows = list(pool.map(fetch, select(table.to_pylist())))
    (folder / "rows.json").write_text(json.dumps(rows), encoding="utf-8")
    build(folder, "main", frozen(folder))
    build(folder, "repeat", rows[:1000])


def build(folder, name, rows, definition=DEFINITION, *, sample=None):
    directory = folder / name
    directory.mkdir()
    subjects, ranges = {}, {}
    with RecordStore(directory / "trial.sqlite", layer="inventory-trial") as db:
        db.define_feature(**definition, author_id="example")
        db.schedule_feature(definition["key"], every="quarter", start="2021-03-31")
        for row in rows:
            cik = row["cik"]
            if cik not in subjects:
                subjects[cik] = db.create("Entity", text=row["company"], author_id="example", attributes={"cik": cik}).id
            if not row.get("ranges"):
                continue
            body = gzip.decompress(cached(sample or folder, row).read_bytes())
            if sha256(body).hexdigest() != row["sha256"]:
                raise ValueError("cached source changed")
            title = f"{row['company']} {row['form']} period end {row['period'] or 'unknown'}"
            doc = db.ingest_source(description=title, document_text=body.decode(), author_id="example",
                                   attributes={"published": row["published"], "form": row["form"],
                                               "url": SEC + row["filing"]})
            db.create_link(doc.id, subjects[cik], "about", author_id="example")
            ranges[doc.id] = row["ranges"]
    (directory / "ids.json").write_text(json.dumps(dict(subjects=subjects, ranges=ranges)), encoding="utf-8")


def run(directory, harness, workers=16, key=KEY):
    ids = json.loads((directory / "ids.json").read_text(encoding="utf-8"))
    with (directory / "readings.jsonl").open("a", encoding="utf-8") as log:
        result = run_features(directory / "trial.sqlite", key, ids["subjects"].values(), harness=harness, workers=workers,
                              end="2025-12-31", forms=["10-K", "10-Q"], reading="single", passage_ranges=ids["ranges"],
                              max_age_months=3, session_minutes=3, author_id="benchmark/claude-haiku-5-5",
                              on_result=lambda r: print(json.dumps(asdict(r)), file=log, flush=True))
    with (directory / "summary.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps(dict(elapsed=result.elapsed_seconds, usage=result.usage, remaining=result.remaining)), file=log)
    return result.remaining


def export(directory, rows, definition=DEFINITION):
    key = definition["key"]
    subjects = json.loads((directory / "ids.json").read_text(encoding="utf-8"))["subjects"]
    with RecordStore(directory / "trial.sqlite", as_of="2025-12-31", read_only=True) as db:
        if db.read_feature(key).instructions != definition["instructions"]:
            raise ValueError("different feature definition")
        values = {(v["entity_id"], v["date"]): v for subject in subjects.values()
                  for v in db.feature_values(key, entity_id=subject).values}
        for r in rows:
            if r["cik"] not in subjects:
                continue
            v = values.get((subjects[r["cik"]], r["cutoff"]))
            spans, reason = [], ""
            if "filing" not in r:
                status = "no_report"
            elif not r.get("sha256"):
                status = "unavailable"
            elif not r["ranges"]:
                status = "no_match"
            elif v is None:
                status = "pending"
            else:
                status, reason = v["value"] or "uncertain", v["text"]
                for c in v["evidence"]:
                    source, a, b = c["source_id"], c["start_byte"], c["end_byte"]
                    if (db.source_fingerprint(source)[0] != r["sha256"] or c["source"]["published"] != r["published"]
                            or c["source"]["url"] != SEC + r["filing"] or r["published"][:10] > r["cutoff"]
                            or db.read_source_text(source, start_byte=a, end_byte=b) != c["quote"]):
                        raise ValueError(f"citation mismatch for {r['filing']}")
                    spans.append((a, b))
                if v["value"] and not spans:
                    raise ValueError("uncited classification")
            yield {k: r.get(k, "") for k in ("cik", "company", "cutoff", "period", "form", "published", "filing",
                                             "sha256", "stratum", "hits")} | dict(
                status=status, indicator={definition["categories"][0]: 1, "other": 0, "no_match": 0}.get(status),
                citations=json.dumps(spans), explanation=reason)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "run", "export"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    directory = args.folder / ("repeat" if args.repeat else "main")
    if args.action == "prepare":
        if not args.index:
            parser.error("prepare needs --index")
        prepare(args.folder, args.index)
    elif args.action == "run":
        frozen(args.folder)
        os.environ["ANTHROPIC_MODEL"] = "claude-haiku-5-5"
        if run(directory, ClaudeCode()):
            raise SystemExit("unfinished dates, rerun to resume")
    else:
        data = list(export(directory, frozen(args.folder)))
        with (directory / "panel.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
