"""Write the files behind the risk map on the home page and the Risk model page (site/risk-map/).

Usage: RISK_MODEL/.venv/bin/python risk_map.py RISK_MODEL [KEEP]

RISK_MODEL is a checkout of the risk model, whose own Python runs this so that its ledger can be read: the
answers come from the same code as its ledger server (scripts/ledger_server.py), over a stored run. Nothing
here is computed beyond choosing what to keep and rounding: every number is the model's forecast as of the
map's date, and every sentence is one the model's record quotes from an annual report.

    index.json        the dates that have a map, and every company: ticker, name, sector, industry
    YYYY-MM-DD.json   one date: where each company sits, its forecast volatility and the share of its risk that
                      is its own; each company's KEEP strongest links (default 8) with their five named parts;
                      the strongest links that nothing names; the pending deals behind any link
    mix-NN.json       what each company sells, as its annual reports said it, with the sentence for each line.
                      Sixteen files, by company number, so that opening one pair loads little.

Numbers are stored as whole numbers to keep the files small: positions in thousandths of the map's half-width,
volatility in thousandths, everything else in hundredths.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "risk-map"
SHARDS = 16
UNNAMED = 25  # the strongest links that nothing names, kept whatever their rank


def write(name: str, value) -> int:
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    (OUT / name).write_text(text, encoding="utf-8")
    return len(text.encode())


def one_map(book, date: str, keep: int) -> tuple[dict, set[int]]:
    m = json.loads(book.map(date))
    links = [{"i": a[0], "j": a[1], "parts": a[3:8], "overlap": a[8], "common": a[9]} for a in m["links"]]
    for link in links:
        link["strength"] = sum(link["parts"])
    rank: dict[int, int] = {}
    ends: dict[int, list[int]] = {}
    for n, link in enumerate(links):
        ends.setdefault(link["i"], []).append(n)
        ends.setdefault(link["j"], []).append(n)
    for mine in ends.values():
        mine.sort(key=lambda n: -links[n]["strength"])
        for place, n in enumerate(mine):
            rank[n] = min(rank.get(n, 99), place)
    unnamed = sorted((n for n, k in enumerate(links) if k["common"] == 0 and not k["overlap"] > 0),
                     key=lambda n: -links[n]["parts"][4])[:UNNAMED]
    chosen = sorted({n for n, place in rank.items() if place < keep} | set(unnamed))
    deals = []
    for n in chosen:
        link = links[n]
        if link["parts"][3] > 0.004:
            a, b = m["nodes"][link["i"]][0], m["nodes"][link["j"]][0]
            for deal in book.pair(a, b, date)["deals"]:
                deals.append([link["i"], link["j"], deal["acquirer"], deal["target"], deal["quote"]])
    hundredths = lambda v: int(round(v * 100))
    out = {
        "date": m["date"],
        "nodes": [[a[0], int(round(a[1] * 1000)), int(round(a[2] * 1000)), round(a[3], 1), int(round(a[4] * 1000)),
                   hundredths(a[5])] for a in m["nodes"]],
        "links": [[links[n]["i"], links[n]["j"], *[hundredths(v) for v in links[n]["parts"]], hundredths(links[n]["overlap"]),
                   links[n]["common"]] for n in chosen],
        "deals": deals,
    }
    return out, {a[0] for a in m["nodes"]}


def main(args: list[str]) -> None:
    repo, keep = Path(args[0]).expanduser().resolve(), int(args[1]) if len(args) > 1 else 8
    sys.path[:0] = [str(repo), str(repo / "scripts")]
    from ledger_server import Book  # the risk model's own reader of its ledger

    book = Book("ledger_main")
    OUT.mkdir(exist_ok=True)
    meta = book.meta()
    total, seen = 0, {}
    for date in meta["maps"]:
        out, companies = one_map(book, date, keep)
        total += write(f"{date}.json", out)
        for c in companies:
            seen.setdefault(c, []).append(date)
        print(date, len(out["nodes"]), "companies", len(out["links"]), "links", len(out["deals"]), "deals", flush=True)
    total += write("index.json", {"dates": meta["maps"], "companies": [
        [c["ticker"], c["name"], c["sector"], c["industry"]] for c in meta["companies"]]})
    # What each company sells: the report in force on each map date, each report written once.
    shards: list[dict] = [{} for _ in range(SHARDS)]
    for c, dates in sorted(seen.items()):
        reports, have = [], set()
        for date in dates:
            mix = book._mix(c, date)
            if mix and mix["published"] not in have:
                have.add(mix["published"])
                reports.append([mix["published"], [[x["name"], int(round(x["share"] * 100)), x.get("quote") or ""]
                                                   for x in mix["lines"]]])
        if reports:
            shards[c % SHARDS][str(c)] = reports
    for n, shard in enumerate(shards):
        total += write(f"mix-{n:02d}.json", shard)
    print(f"{len(meta['maps'])} maps, {len(seen)} companies, {total / 1e6:.1f} MB in {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
