"""Revenue by reported geographic area at each fiscal year and cutoff."""

import re

from .api import _pandas
from .features import _source_time
from .returns import _check_frame, _dates, _identities, _numbers


def _area(label):
    if not isinstance(label, str):
        raise ValueError("Supply geographic labels as text")
    name = re.sub(r"\s*\((?:[a-z]|\d+)\)$", "", label.strip().casefold())
    if not name:
        raise ValueError("Use nonblank geographic labels")
    if name in {"us", "u.s.", "u.s", "usa", "u.s.a.", "inside united states", "united states of america"}:
        return "united states"
    return name


def _amount(sales, citations):
    """A printed magnitude is necessary, though insufficient to establish the right year and row."""
    pattern = r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d)"
    return any(float(token.replace(",", "")) == sales for item in citations
               for token in re.findall(pattern, item["quote"]))


def _prepare(frame, columns, stamp):
    pd = _pandas()
    _check_frame(frame, "sales", {"cik", "date", "period", "sales", stamp, *columns})
    rows = frame.reset_index(drop=True).copy()
    rows["cik"] = _identities(rows.cik)
    rows["date"] = _dates(rows.date, "date")
    if not rows.period.dropna().astype("string").str.fullmatch(r"FY[0-9]{4}").all():
        raise ValueError("Label annual periods FYyyyy")
    rows["sales"] = _numbers(rows.sales, "sales")
    supplied = rows[stamp].notna()
    times = rows[stamp].map(lambda t: _source_time({"published": str(t)}))
    rows[stamp] = pd.to_datetime(times, utc=True)
    missing = rows[stamp].isna() & (rows.sales.notna() | supplied)
    if missing.any() or (rows[stamp].dt.tz_localize(None).dt.normalize() > rows.date).any():
        raise ValueError("Supply publication times with time zones by each cutoff")
    return rows


def _exposure(group, row, check, country, home):
    if group.area.isna().all() and group.sales.isna().all():
        return "missing"
    if group.area.isna().any() or group.sales.isna().any() or group.period.isna().any():
        return "incomplete"
    bases = {"origin", "destination", "billing", "customer", "headquarters", "unspecified"}
    if group.basis.nunique(dropna=False) != 1 or not group.basis.isin(bases).all():
        return "basis"
    row["basis"] = group.basis.iloc[0]
    values = group.sales.set_axis(group.area.map(_area))
    if values.index.has_duplicates:
        return "overlap"
    if "total" not in values or len(values) < 2 or values.min() < 0 or values["total"] <= 0:
        return "incomplete"
    total, parts = values["total"], values.drop("total")
    row["reported_sales"] = total
    if check is None or check.date > row["date"] or _pandas().isna(check.sales):
        return "unverified"
    for item in getattr(check, "inputs", []):
        refs = item.get("evidence", [])
        if refs:
            if "source" in row and any(ref["source_id"] != row["source"] for ref in refs):
                return "unverified"
            row["total_reading"] = item.get("id")
            if not _amount(check.sales, refs):
                return "citation"
    row["company_sales"] = check.sales
    if abs(check.sales - total) > .001 * total:
        return "scope"
    if abs(parts.sum() - total) > .001 * total or parts.max() > total:
        return "gap"
    if "evidence" in group and any(not _amount(r.sales, r.evidence.get("sales", [])) for r in group.itertuples()):
        return "citation"
    row["area_concentration"] = ((parts / parts.sum()) ** 2).sum()
    if country in parts:
        row["country_share"] = parts[country] / total
    if home in parts:
        row["international_share"] = 1 - parts[home] / total
    return "ok"


def geographic_exposure(rows, totals, *, country, home="United States"):
    """Compare an annual TableFeature with consolidated revenue from compute("sales").

    Return fractions. Annual change is a difference of international shares
    between consecutive fiscal years on the same known attribution basis.
    """
    pd = _pandas()
    country, home = _area(country), _area(home)
    areas = _prepare(rows, {"area", "basis"}, "available")
    totals = _prepare(totals, set(), "sales_available")
    checks = {}
    for check in totals.dropna(subset=["period", "sales_available"]).itertuples():
        key = check.cik, check.period, check.sales_available
        if key in checks:
            raise ValueError("Supply one consolidated sales figure per issuer, period and publication time")
        checks[key] = check

    results, history = [], {}
    metadata = ["cik", "company", "date", "period", "available", "reading", "source", "url"]
    for (cik, _), group in areas.groupby(["cik", "date"], sort=True):
        row = dict(country=country, home=home, basis=None,
                   total_reading=None, prior_reading=None, prior_total_reading=None)
        for key in metadata:
            if key in group:
                if group[key].nunique(dropna=False) != 1:
                    raise ValueError("Supply one geographic table per issuer and cutoff")
                row[key] = group[key].iloc[0]
        period = row["period"]
        check = checks.get((cik, period, row["available"]))
        row["status"] = _exposure(group, row, check, country, home)
        if pd.notna(period):
            year = int(period[2:])
            prior = history.get((cik, year - 1))
            if (prior and "international_share" in prior and "international_share" in row
                    and row["basis"] == prior["basis"] != "unspecified"):
                row["international_change"] = row["international_share"] - prior["international_share"]
                row["prior_reading"] = prior.get("reading")
                row["prior_total_reading"] = prior.get("total_reading")
                row["available"] = max(row["available"], prior["available"])
            history[cik, year] = dict(row, available=group.available.iloc[0])
        results.append(row)
    frame = pd.DataFrame(results)
    for col in ("reported_sales", "company_sales", "area_concentration", "country_share",
                "international_share", "international_change"):
        frame[col] = pd.array([r.get(col) for r in results], dtype="Float64")
    return frame
