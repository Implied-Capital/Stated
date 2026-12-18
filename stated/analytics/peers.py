"""Business-mix benchmarks for quarterly organic revenue growth in the local catalog."""

from collections import defaultdict
from datetime import date
import json
from math import fsum, isclose

from ..utils.dates import _day, _is_day, _source_time, _today
from ..features.derived import _allocations, _period, _weights
from ..features import _available, _values
from ..utils.frames import _cik, _pandas
from ..storage.store import RecordStore, _names
from ..storage.workspace import _workspace


_BASES = ("company_reported", "assembled", "unadjusted")
_MAX_AGE = 135
_WINDOW = 35
_PEER_FIELDS = ("cik", "company", "period_end", "growth", "basis", "available",
                "growth_id", "mix_id", "filing_id")


def _calendar(store):
    """Only a dated fiscal label from a periodic report can resolve a quarter."""
    reports = defaultdict(list)
    for identity, encoded in store._db.execute(
            f"""SELECT r.id, r.attributes FROM records r WHERE r.kind = 'Source'
                AND json_extract(r.attributes, '$.fiscal_period') IS NOT NULL
                AND json_extract(r.attributes, '$.form') IN ('10-Q', '10-K')
                AND {store._seen('r')}"""):
        attrs = json.loads(encoded)
        quarter = attrs.get("fiscal_period")
        if attrs["form"] == "10-K" and quarter == "FY":
            quarter = "Q4"
        elif attrs["form"] != "10-Q" or quarter not in ("Q1", "Q2", "Q3"):
            continue
        stamp = _source_time(attrs)
        if not stamp or not attrs.get("cik") or not _is_day(attrs.get("period")):
            continue
        period = f"FY{attrs.get('fiscal_year')}{quarter}"
        reports[_cik(attrs["cik"]), period].append((stamp, identity, date.fromisoformat(attrs["period"])))
    return reports


def _readings(store, name, *, mix=False):
    definition = store.read_feature(name)
    if definition.type != "number" or bool(definition.categories) != mix:
        raise ValueError(f"Expected the published definition of {name}")
    members = _allocations(store, definition.id) if mix else None
    events, issuers, seen = [], {}, set()
    for entity, company, identity, day, encoded in _values(store, definition.id):
        if entity not in issuers:
            cik = _cik(store.read(entity).attributes.get("cik"))
            if cik in seen:
                raise ValueError(f"Multiple companies with CIK {cik} in {name}")
            issuers[entity] = cik
            seen.add(cik)
        attrs = json.loads(encoded)
        company = (attrs.get("published_issuer") or {}).get("company") or company
        standing = members(entity, day) if mix else None
        stamp = _available(store, store._record_key(identity), day, standing=standing)
        row = dict(cik=issuers[entity], company=company, id=identity, date=day,
                   available=_source_time({"published": stamp}), value=attrs.get("value"),
                   period=_period(attrs.get("period")), basis=attrs.get("basis"))
        if mix:
            weights = _weights(dict(value=row["value"], members=standing)) or ()
            row["lines"] = {m["member"]: (w, m["id"]) for m, w in zip(standing, weights) if w > 0}
        events.append(row)
    return iter(sorted(events, key=lambda row: row["date"]))


def _snapshots(events, days):
    """Apply same-day updates before taking each snapshot, including explicit unknowns."""
    current, event = {}, next(events, None)
    for day in days:
        while event and event["date"] <= day:
            previous = current.get(event["cik"], {}).get("period")
            period = event["period"]
            # A revision of an earlier quarter cannot replace a newer quarter.
            if not (period and previous and period[:2] == previous[:2] and len(period) == len(previous)
                    and period < previous):
                current[event["cik"]] = event
            event = next(events, None)
        yield current


def _median(pairs):
    ordered = sorted(pairs)
    half = fsum(w for _, w in ordered) / 2
    running = 0
    for i, (value, weight) in enumerate(ordered):
        running += weight
        if isclose(running, half, rel_tol=1e-12) and i + 1 < len(ordered):
            return (value + ordered[i + 1][0]) / 2
        if running >= half:
            return value


def _subject(day, growth, mix, reports, bases):
    row = dict(date=day, cik=growth["cik"], company=growth["company"], period=growth["period"],
               growth=growth["value"], basis=growth["basis"], growth_id=growth["id"],
               mix_id=mix["id"] if mix else None, period_end=None, filing_id=None,
               peer_growth=None, primary_growth=None, excess_growth=None, excess_growth_available=None,
               peer_count=0, lines=())
    filings = [f for f in reports if f[0].date().isoformat() <= day]
    if growth["value"] is None or not growth["available"]:
        row["status"] = "missing growth"
    elif growth["basis"] not in bases:
        row["status"] = "excluded basis"
    elif not mix or not mix["lines"] or not mix["available"]:
        row["status"] = "incomplete mix"
    elif len({f[2] for f in filings}) != 1:
        row["status"] = "unresolved quarter"
    else:
        stamp, row["filing_id"], end = min(filings)
        row["period_end"] = end
        if end > growth["available"].date() or end > stamp.date() or (date.fromisoformat(day) - end).days > _MAX_AGE:
            row["status"] = "stale or inconsistent quarter"
        else:
            row["status"] = "eligible"
            row["available"] = max(stamp, growth["available"], mix["available"])
    return row


def _line(row, line, share, member, candidates):
    peers = tuple(p for p in candidates if p["cik"] != row["cik"]
                  and abs((p["period_end"] - row["period_end"]).days) <= _WINDOW)
    pairs = [(p["growth"], p["weight"]) for p in peers]
    total = fsum(w for _, w in pairs)
    center = deviation = None
    if len(peers) >= 5 and (total >= 3 or isclose(total, 3, rel_tol=1e-12)):
        center = _median(pairs)
        deviation = _median([(abs(g - center), w) for g, w in pairs])
    return dict(line=line, share=share, member_id=member, peers=peers, growth=center, mad=deviation)


def _benchmark(rows, mixes):
    # Build an inverted index by business line. Each peer contributes its whole-company
    # growth with weight equal to the fraction of its own revenue from this line.
    index = defaultdict(list)
    for row in rows:
        if row["status"] == "eligible":
            for line, (weight, member) in mixes[row["cik"]]["lines"].items():
                peer = {k: row[k] for k in _PEER_FIELDS}
                index[line].append(dict(peer, weight=weight, member_id=member))
    for row in rows:
        if row["status"] != "eligible":
            continue
        lines = tuple(_line(row, line, share, member, index[line])
                      for line, (share, member) in sorted(mixes[row["cik"]]["lines"].items()))
        row["lines"] = lines
        row["peer_count"] = len({p["cik"] for line in lines for p in line["peers"]})
        if any(line["growth"] is None for line in lines):
            row["status"] = "thin peer group"
        else:
            row["status"] = "ok"
            row["primary_growth"] = max(lines, key=lambda line: line["share"])["growth"]
            row["peer_growth"] = fsum(line["share"] * line["growth"] for line in lines)
            row["excess_growth"] = row["growth"] - row["peer_growth"]
            latest = max(p["available"] for line in lines for p in line["peers"])
            row["excess_growth_available"] = max(row["available"], latest)


def mix_adjusted_growth(as_of=None, *, db=None, bases=_BASES):
    """Compare the latest organic growth to a leave-one-out benchmark on one or more UTC dates.

    Each business line requires five peers and at least three full-company equivalents
    of revenue share. The target's mix weights the line medians. Results are fractions.
    """
    pd = _pandas()
    days = sorted({_day(d, "as_of") for d in _names(_today() if as_of is None else as_of, "as_of")})
    if not days or days[-1] > _today():
        raise ValueError("Supply at least one cutoff through today")
    bases = _names(bases, "bases")
    if not bases or set(bases) - {*_BASES, "partly_adjusted"}:
        raise ValueError("Choose one or more known organic growth bases")
    with RecordStore(_workspace(db, create=False), as_of=days[-1], read_only=True) as store:
        store._db.execute("BEGIN")
        growth = _readings(store, "organic_revenue_growth")
        mixes = _readings(store, "business_mix", mix=True)
        calendar = _calendar(store)

    results = []
    for day, readings, allocations in zip(days, _snapshots(growth, days), _snapshots(mixes, days)):
        rows = [_subject(day, g, allocations.get(cik), calendar[cik, g["period"]], bases)
                for cik, g in sorted(readings.items())]
        _benchmark(rows, allocations)
        results.extend(rows)
    columns = ["date", "cik", "company", "period", "period_end", "basis", "growth", "peer_growth",
               "primary_growth", "excess_growth", "excess_growth_available", "peer_count", "status",
               "growth_id", "mix_id", "filing_id", "lines"]
    frame = pd.DataFrame(results, columns=columns)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["period_end"] = pd.to_datetime(frame["period_end"])
    frame["excess_growth_available"] = pd.to_datetime(frame["excess_growth_available"], utc=True)
    for name in ("growth", "peer_growth", "primary_growth", "excess_growth"):
        frame[name] = frame[name].astype("Float64")
    return frame
