"""Write what the Risk model page shows from the stored research run behind the risk map.

Usage: RISK_MODEL/.venv/bin/python site/risk_ledger.py RISK_MODEL

RISK_MODEL is a checkout of the risk model that made the stored run. It is not part of this repository, and its
own Python runs this script so that its reader of the run can be imported. Nothing here is computed beyond
choosing what to show, adding up and rounding: every number is one the run stored before the day it describes.

    risk-model/ledger.json      days    a few fixed stock-days: the return in six pieces that add up to it, the
                                        size the forecast expected of each piece, and how the stock's forecast
                                        variance divided the evening before
                                sized   realized over forecast variance of each piece and of the whole return,
                                        over the years after the ones the run's settings were chosen on, and how
                                        often a stock's own piece fell beyond two standard deviations
    risk-map/risk-DATE.json     for each company on the map of DATE, in the order of that map's nodes: how the
                                variance forecast for the next trading day divides between the market, industry,
                                style, unnamed shared movement, and the company and its peers
    risk-map/days.json          the trading days of the run, which the files below number from zero
    risk-map/days/N.json        company N of the map's index, day by day: its return, the standard deviation the
                                forecast gave it the evening before, its scheduled release days, the days it fell
                                outside two standard deviations, and its largest own moves (see `history`)

Whole numbers throughout. Returns, pieces and expected sizes are in hundredths of a percent, variance ratios in
hundredths, shares in percent. Pieces are rounded so that they still add up to the rounded return, and shares
so that they add up to 100. A share can be below zero: it is that part's covariance with the whole return.

What is written of each day is the forecast's size for the whole return, as one standard deviation. The six
pieces and their forecast sizes are written only for the days named in DAYS and, for the own piece, for each
company's largest own moves. The model's code, settings and parameters stay out of this repository.
"""

from __future__ import annotations

import json
import sys
from math import erfc, floor, sqrt
from pathlib import Path

import numpy as np

SITE = Path(__file__).resolve().parent
PIECES = ("market", "industry", "style", "unnamed", "peers", "own")
RISK = ("market", "industry", "style", "unnamed", "specific", "release", "after_move")

# The days shown, each chosen because it shows a different thing the split can say. `peer` is a company the
# reader is asked about on the same day; what is said of it is checked below against what the reader answers.
DAYS = [
    {"key": "market", "tab": "The market", "ticker": "JPM", "name": "JPMorgan Chase", "date": "2025-04-09"},
    {"key": "industry", "tab": "The industry", "ticker": "USB", "name": "U.S. Bancorp", "date": "2023-03-13"},
    {"key": "own", "tab": "Its own results", "ticker": "TSLA", "name": "Tesla", "date": "2024-10-24"},
    {"key": "peer", "tab": "A peer's results", "ticker": "DLTR", "name": "Dollar Tree", "date": "2023-06-01",
     "peer": ("DG", "Dollar General")},
    {"key": "deal", "tab": "A pending deal", "ticker": "DFS", "name": "Discover Financial Services", "short": "Discover",
     "date": "2025-01-22", "peer": ("COF", "Capital One")},
]


def whole(values, total: int) -> list[int]:
    """Round to whole numbers that add up to `total`: round down, then give what is left to the largest remainders."""
    low = [floor(v) for v in values]
    order = sorted(range(len(values)), key=lambda n: low[n] - values[n])
    for n in order[: total - sum(low)]:
        low[n] += 1
    return low


def signed(v: int) -> str:
    return f"{'+' if v >= 0 else '−'}{abs(v) / 100:.2f}"


def pretty(label: str) -> str:
    return label.replace("_", " ").capitalize()


def one_day(book, spec: dict, find: dict) -> dict:
    L, date = book.ledger, spec["date"]
    c = find[spec["ticker"]]
    s = book.stock(c, date, date)
    assert s["dates"] == [date], (spec["ticker"], s["dates"])
    row, col = L.row(date), book.col[c]
    exact = L.value[row, col].astype(float)
    # The six pieces add up to the stock's return, as the panel of returns has it.
    assert abs(exact.sum() - float(book.panel.ret[row, col])) < 1e-6, spec["ticker"]
    ret = int(round(exact.sum() * 1e4))
    pieces = whole(exact * 1e4, ret)
    assert sum(pieces) == ret
    risk = L.risk[row, col].astype(float)
    shares = whole(risk * 100, 100)
    release = bool(s["release"][0])
    out = {
        "key": spec["key"], "tab": spec["tab"], "ticker": spec["ticker"], "name": spec["name"], "date": date,
        "ret": ret, "pieces": pieces, "sd": [int(round(v * 1e4)) for v in s["sd"][0]],
        "total_sd": int(round(s["total_sd"][0] * 1e4)),
        # market, industry, style, unnamed, what is left to the company and its peers (with what follows the
        # company's own large move), and the jump of a scheduled release
        "risk": [*shares[:4], shares[4] + shares[6], shares[5]],
        "why": {"industry": pretty(book.companies[c]["industry"])},
    }
    big = max(range(6), key=lambda p: abs(pieces[p]))
    part = f"{signed(pieces[big])} of the {signed(ret)}% return"
    if spec["key"] == "market":
        assert big == 0 and not release
        out["says"] = f"The market piece is {part}, {abs(pieces[0]) / out['sd'][0]:.1f} times the size the forecast expected of it."
    elif spec["key"] == "industry":
        assert big == 1 and not release
        out["says"] = f"The industry piece is {part}. The company's own piece is {signed(pieces[5])}."
    elif spec["key"] == "own":
        assert big == 5 and release
        out["says"] = (f"The company reported results. Its own piece is {part}, and the jump expected on results "
                       f"was {out['risk'][5]}% of its forecast variance.")
        out["why"]["own"] = "Results day"
    else:
        assert big == 4 and not release
        (ticker, name), short = spec["peer"], spec.get("short", spec["name"])
        p = find[ticker]
        other = book.stock(p, date, date)
        assert other["release"][0] == 1, ticker
        moved = int(round(other["ret"][0] * 1e4))
        told = f"{name} reported results and {'rose' if moved > 0 else 'fell'} {abs(moved) / 100:.2f}%"
        if spec["key"] == "deal":
            deals = book.pair(c, p, date)["deals"]  # the reader lists only a deal in which `peer` is the buyer
            assert len(deals) == 1, deals
            out["says"] = f"{name} has a pending deal to acquire {short}. {told}. The peers piece is {part}."
            out["why"]["peers"] = f"Pending deal: {name} to acquire {short}"
            out["quote"] = deals[0]["quote"]
        else:
            # The link between the two on the last map before the day, and its place among the company's links.
            last = [d for d in book.maps if d < date][-1]
            m = json.loads(book.map(last))
            at = {a[0]: n for n, a in enumerate(m["nodes"])}
            mine = sorted(((sum(a[3:8]), a[0] + a[1] - at[c]) for a in m["links"] if at[c] in a[:2]), reverse=True)
            assert mine[0][1] == at[p], (ticker, mine[:3])
            out["says"] = f"{short} did not report. {told}. The peers piece is {part}."
            out["why"]["peers"] = f"{name} is its strongest link on the map ({mine[0][0]:.2f})"
    return out


def sized(book) -> dict:
    """Whether each piece was as large as the forecast said, over the years the run's settings were not chosen on."""
    L = book.ledger
    a, b = L.row(book.meta()["holdout"]), int(book.days[-1]) + 1
    v, w, total = L.value[a:b].astype(float), L.var[a:b].astype(float), L.total[a:b].astype(float)
    ok = np.isfinite(v[..., 0])
    ratio = {piece: np.nansum(v[..., p] ** 2) / np.nansum(w[..., p]) for p, piece in enumerate(PIECES)}
    ratio["whole"] = np.sum(v.sum(axis=2)[ok] ** 2) / np.sum(total[ok])
    z = v[..., 5] / np.sqrt(w[..., 5])
    beyond = float(np.mean(np.abs(z[np.isfinite(z)]) > 2))
    return {"from": str(L.dates[a]), "to": str(L.dates[b - 1]), "ratio": {k: int(round(x * 100)) for k, x in ratio.items()},
            "beyond": int(round(beyond * 1000)), "normal": int(round(erfc(2 / sqrt(2)) * 1000))}


def shares(book, date: str) -> dict:
    """How each company's variance forecast for the day after `date` divides, in the order of the site's map of it."""
    L = book.ledger
    row = L.row(date) + 1  # the row of a day holds the forecast made at the close of the day before
    nodes = json.loads((SITE / "risk-map" / f"{date}.json").read_text())["nodes"]
    out = []
    for node in nodes:
        r = L.risk[row, book.col[node[0]]].astype(float)
        if not np.isfinite(r).all():
            out.append(None)
            continue
        s = whole(r * 100, 100)
        # A scheduled release and what follows the company's own large move belong with what is left to the
        # company and its peers. The release is also written on its own, after the five, when there is one.
        five = [*s[:4], s[4] + s[5] + s[6]]
        out.append(five + [s[5]] if s[5] else five)
    return {"date": date, "day": str(L.dates[row]), "shares": out}


WINDOW, MOVES = 253, 5  # the trading days the page shows up to a map's date, and the own moves it lists


def history(book, c: int, ends: list[int]) -> dict | None:
    """One company, day by day: its return and the standard deviation the forecast gave it the evening before.

    Days are numbered as in days.json. `runs` are stretches of consecutive days: the first day, then the returns
    and the standard deviations. `release` lists the days of a scheduled release and `out` the days the return
    fell outside two standard deviations. `moves` holds every day that is among the MOVES largest own pieces,
    against the size expected of them, in the WINDOW days up to one of the map's dates (`ends`): the day, the
    return, the own piece and the standard deviation the forecast gave the own piece."""
    L, col, days = book.ledger, book.col[c], book.days
    v, total = L.value[days, col].astype(float), L.total[days, col].astype(float)
    have = np.nonzero(np.isfinite(v[:, 0]) & np.isfinite(total))[0]
    if not len(have):
        return None
    ret, sd = v[have].sum(axis=1), np.sqrt(total[have])
    bp = lambda x: [int(n) for n in np.round(np.asarray(x) * 1e4)]
    runs, cuts = [], np.nonzero(np.diff(have) != 1)[0] + 1
    for part in np.split(np.arange(len(have)), cuts):
        runs.append([int(have[part[0]]), bp(ret[part]), bp(sd[part])])
    own, own_sd = v[have, 5], np.sqrt(L.var[days, col][have, 5].astype(float))
    size = np.abs(own) / own_sd
    top: set[int] = set()
    for end in ends:
        inside = np.nonzero((have > end - WINDOW) & (have <= end) & np.isfinite(size))[0]
        top.update(int(n) for n in inside[np.argsort(-size[inside])[:MOVES]])
    moves = [[int(have[n]), *bp([ret[n], own[n], own_sd[n]])] for n in sorted(top)]
    return {"runs": runs, "release": [int(n) for n in have[book.release[days, col][have]]],
            "out": [int(n) for n in have[np.abs(ret) > 2 * sd]], "moves": moves}


def write(path: Path, value) -> int:
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")
    return len(text.encode())


def main(args: list[str]) -> None:
    repo = Path(args[0]).expanduser().resolve()
    sys.path[:0] = [str(repo), str(repo / "scripts")]
    from ledger_server import Book  # the risk model's own reader of its stored run
    from riskmodel.ledger import split

    assert (split.PIECES, split.RISK) == (PIECES, RISK)
    book = Book("ledger_main")
    meta = book.meta()
    index = json.loads((SITE / "risk-map" / "index.json").read_text())
    # The site's map must be the one this run wrote: the same dates and the same companies in the same order.
    assert index["dates"] == meta["maps"], "the site's map is from another run"
    assert [c[0] for c in index["companies"]] == [c["ticker"] for c in meta["companies"]], "the site's map is from another run"
    find = {c["ticker"]: n for n, c in enumerate(meta["companies"])}

    days = [one_day(book, spec, find) for spec in DAYS]
    check = sized(book)
    total = write(SITE / "risk-model" / "ledger.json", {"days": days, "sized": check})
    for d in days:
        print(d["date"], d["ticker"], signed(d["ret"]), dict(zip(PIECES, d["pieces"])), "risk", d["risk"])
    print("sized", check)
    for date in meta["maps"]:
        out = shares(book, date)
        total += write(SITE / "risk-map" / f"risk-{date}.json", out)
        have = [s for s in out["shares"] if s]
        print(date, "for", out["day"], len(have), "of", len(out["shares"]), "companies,", sum(len(s) == 6 for s in have),
              "due to report,", sum(min(s) < 0 for s in have), "with a share below zero")
    print(f"{len(days)} days, {len(meta['maps'])} dates of shares, {total / 1e3:.0f} kB")

    # Each company day by day. A map's date is a day of the run or, for the first map, the day before its first.
    dates = meta["dates"]
    ends = [int(np.searchsorted(np.array(dates), date, side="right")) - 1 for date in meta["maps"]]
    folder = SITE / "risk-map" / "days"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    total, count = write(SITE / "risk-map" / "days.json", {"dates": dates, "window": WINDOW, "moves": MOVES}), 0
    for c in range(len(meta["companies"])):
        out = history(book, c, ends)
        if out is not None:
            total, count = total + write(folder / f"{c}.json", out), count + 1
    print(f"{count} companies day by day over {len(dates)} days, {total / 1e6:.1f} MB")


if __name__ == "__main__":
    main(sys.argv[1:])
