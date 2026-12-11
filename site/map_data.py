"""Build map-data.json, the companies the home page's map draws.

Every value is public record: index membership by month and the list of documents from the filings dataset
(https://data.statedlabs.com), and each company's name, industry code and annual revenue from the SEC. Nothing
is invented. Run it from a filings-text checkout's environment:

    python map_data.py /path/to/filings-text/universe/russell1000.json /path/to/cache

The links between companies are the one part a model read: map-links-read.json holds each customer and supplier
a feature run found named in a company's annual report, with the passage that names it, and is joined in here.

It needs pyarrow, and it asks the SEC for about 1,700 small files the first time; the cache folder keeps them.
"""
import bisect
import datetime
import json
import math
import random
import sys
import time
import urllib.request
from pathlib import Path

import pyarrow.parquet as pq

START = datetime.date(2016, 1, 1)
AGENT = "stated-map-build/0.1"
YEARS = range(2015, 2026)
# A company reports revenue under one of these, depending on its kind and the year.
REVENUE = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax",
           "SalesRevenueNet", "RevenuesNetOfInterestExpense", "InterestAndDividendIncomeOperating"]
SECTORS = ["Technology", "Semiconductors", "Communications", "Consumer", "Health care", "Financials", "Industrials",
           "Materials", "Energy", "Utilities", "Real estate"]
# Where each sector starts before the clusters are pushed apart, on a 1600 by 900 sheet.
CENTERS = [(330, 270), (650, 150), (170, 560), (460, 660), (800, 750), (800, 450), (1110, 280), (1410, 190), (1440, 510), (1190, 710), (940, 110)]


def sector(sic):
    """The map's sector for an SEC industry code. The grouping is ours; the code is the company's own."""
    s = int(sic or 0)
    def within(*spans):
        return any(low <= s <= high for low, high in spans)
    if s == 3674:
        return 1
    if within((1300, 1399), (2900, 2999), (4922, 4925), (4610, 4619), (5171, 5172), (1220, 1229)):
        return 8
    if within((4900, 4949), (4960, 4991)):
        return 9
    if s == 6798 or within((6500, 6599)):
        return 10
    if s == 6324 or within((2833, 2836), (3840, 3851), (8000, 8099), (8730, 8734), (5047, 5047), (5122, 5122), (3826, 3826)):
        return 4
    if within((6000, 6799)):
        return 5
    if within((7370, 7379), (3570, 3579), (3660, 3679), (3820, 3829), (3690, 3699)):
        return 0
    if within((4800, 4899), (2700, 2799), (7800, 7849)):
        return 2
    if within((1000, 1099), (1400, 1499), (2400, 2499), (2600, 2699), (2800, 2829), (2850, 2899), (3200, 3399), (3080, 3089)):
        return 7
    if within((100, 999), (2000, 2399), (2500, 2599), (2840, 2844), (3000, 3079), (3100, 3199), (3630, 3659), (3711, 3716), (3750, 3751),
              (3900, 3999), (5000, 5999), (7000, 7299), (7900, 7999), (8200, 8299)):
        return 3
    return 6


def fetch(url, path):
    if not path.exists():
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=60) as reply:
                    path.write_bytes(reply.read())
                break
            except Exception as error:   # a company with no record, or a busy server
                if getattr(error, "code", 0) == 404:
                    path.write_text("{}")
                    break
                time.sleep(2 + attempt * 3)
        time.sleep(0.12)
    return json.loads(path.read_text() or "{}") if path.exists() else {}


def day(date):
    return (date - START).days


def month_start(month, after=0):
    year, number = int(month[:4]), int(month[4:]) + after
    return day(datetime.date(year + (number - 1) // 12, (number - 1) % 12 + 1, 1))


def main(universe, cache):
    cache = Path(cache)
    (cache / "sec").mkdir(parents=True, exist_ok=True)
    table = json.loads(Path(universe).read_text())
    final = table["months"][-1]
    # One company is every stretch of membership that shares a filer, whatever its ticker was at the time.
    owner, groups = {}, []
    for stretch in table["stretches"]:
        if stretch["kind"] != "domestic":
            continue
        ciks = [filer["cik"] for filer in stretch["filers"]]
        found = sorted({owner[cik] for cik in ciks if cik in owner})
        if found:
            group = groups[found[0]]
            for other in found[1:]:
                group["stretches"] += groups[other]["stretches"]
                group["ciks"] |= groups[other]["ciks"]
                for cik in groups[other]["ciks"]:
                    owner[cik] = found[0]
                groups[other] = None
            index = found[0]
        else:
            group, index = {"stretches": [], "ciks": set()}, len(groups)
            groups.append(group)
        group["stretches"].append(stretch)
        group["ciks"] |= set(ciks)
        for cik in ciks:
            owner[cik] = index
    groups = [group for group in groups if group]
    owner = {cik: index for index, group in enumerate(groups) for cik in group["ciks"]}

    revenue = {}
    for year in YEARS:
        for tag in REVENUE:
            frame = fetch(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/CY{year}.json", cache / "sec" / f"{tag}-{year}.json")
            for row in frame.get("data", []):
                key = (f"{row['cik']:010d}", year)
                revenue[key] = max(revenue.get(key, 0), row["val"])

    documents = pq.read_table(cache / "index.parquet", columns=["cik", "form", "accepted"]).to_pylist()
    reports = {}
    for row in documents:
        if row["form"] in ("10-K", "10-Q") and row["cik"] in owner:
            reports.setdefault(owner[row["cik"]], []).append((day(row["accepted"].date()), row["form"] == "10-K"))
    through = max(row["accepted"].date() for row in documents)

    companies = []
    for index, group in enumerate(groups):
        stretches = sorted(group["stretches"], key=lambda s: s["first"])
        latest = max((filer for s in stretches for filer in s["filers"]), key=lambda filer: filer["to"])
        record = fetch(f"https://data.sec.gov/submissions/CIK{latest['cik']}.json", cache / "sec" / f"{latest['cik']}.json")
        sizes = []
        for year in YEARS:
            value = max((revenue.get((cik, year), 0) for cik in group["ciks"]), default=0)
            sizes.append(max(0, min(40, round(10 * math.log10(value / 1e8)))) if value > 0 else None)
        known = [size for size in sizes if size is not None]
        for at, size in enumerate(sizes):   # a year with no figure takes the nearest year's
            if size is None:
                near = [(abs(at - other), value) for other, value in enumerate(sizes) if value is not None]
                sizes[at] = min(near)[1] if near else 4
        spans = [[s["ticker"], month_start(s["first"]), None if s["last"] == final else month_start(s["last"], 1)] for s in stretches]
        filed = sorted(reports.get(index, []))
        companies.append({
            "name": record.get("name") or latest["name"], "sic": record.get("sicDescription") or "", "sector": sector(record.get("sic")),
            "spans": spans, "sizes": sizes, "peak": max(known, default=4),
            "annual": [d for d, annual in filed if annual], "quarterly": [d for d, annual in filed if not annual],
            "ciks": sorted(group["ciks"]),
        })

    # Each sector is a disc big enough for every company it ever held; discs are pushed apart until none overlap.
    random.seed(3)
    radius = lambda company: 1.3 + 0.17 * company["peak"]
    discs = []
    for number, center in enumerate(CENTERS):
        members = [company for company in companies if company["sector"] == number]
        discs.append([center[0], center[1], math.sqrt(sum((radius(c) + 1.5) ** 2 for c in members) / 0.5) + 10, members])
    for _ in range(400):
        for a in discs:
            for b in discs:
                if a is b:
                    continue
                dx, dy = a[0] - b[0], a[1] - b[1]
                gap = math.hypot(dx, dy) or 1
                over = a[2] + b[2] + 26 - gap
                if over > 0:
                    a[0] += dx / gap * over * 0.25
                    a[1] += dy / gap * over * 0.25 * 0.6   # spread sideways more than up and down
            a[0] += (800 - a[0]) * 0.004
            a[1] += (450 - a[1]) * 0.008
    for disc in discs:
        placed, members = [], sorted(disc[3], key=lambda c: -c["peak"])
        for rank, company in enumerate(members):
            r = radius(company)
            for attempt in range(300):
                angle, reach = random.random() * math.tau, disc[2] * math.sqrt(random.random()) * (0.25 + 0.75 * rank / len(members))
                x, y = disc[0] + math.cos(angle) * reach, disc[1] + math.sin(angle) * reach
                if all(math.hypot(x - px, y - py) > r + pr + 1.4 for px, py, pr in placed):
                    break
            placed.append((x, y, r))
            company["x"], company["y"] = round(x, 1), round(y, 1)
    left, right = min(d[0] - d[2] for d in discs), max(d[0] + d[2] for d in discs)
    top, bottom = min(d[1] - d[2] for d in discs), max(d[1] + d[2] for d in discs)

    def gaps(days):
        return [d - (days[i - 1] if i else 0) for i, d in enumerate(days)]
    out = {
        "start": START.isoformat(), "through": through.isoformat(), "first_year": YEARS[0],
        "box": [round(left - 30), round(top - 50), round(right + 30), round(bottom + 30)],
        "sectors": [[SECTORS[n], round(d[0]), round(d[1]), round(d[2])] for n, d in enumerate(discs)],
        "companies": [[c["name"], c["sic"], c["sector"], c["x"], c["y"], c["spans"], c["sizes"], gaps(c["annual"]), gaps(c["quarterly"])] for c in companies],
    }
    # Links are what a feature run read from annual reports: a file of them, exported from a research folder, is
    # joined to the companies by SEC number. A link whose other end is not on the map keeps that end's name.
    links = Path(__file__).with_name("map-links-read.json")
    if links.exists():
        place = {cik: at for at, company in enumerate(companies) for cik in company["ciks"]}
        out["links"] = [[place[l["subject_cik"]], place.get(l["other_cik"], l["other"]), l["kind"], l["value"], day(datetime.date.fromisoformat(l["filed"])),
                         l["form"], l["quote"], l["url"]] for l in json.loads(links.read_text()) if l["subject_cik"] in place]
    target = Path(__file__).with_name("map-data.json")
    target.write_text(json.dumps(out, separators=(",", ":")))
    print(len(companies), "companies,", sum(len(c["annual"]) + len(c["quarterly"]) for c in companies), "reports,", target.stat().st_size, "bytes, through", through)
    for number, name in enumerate(SECTORS):
        members = sorted((c for c in companies if c["sector"] == number), key=lambda c: -c["peak"])
        print(f"{name:15} {len(members):4}  " + ", ".join(c["spans"][-1][0] for c in members[:12]))


if __name__ == "__main__":
    main(*sys.argv[1:3])
