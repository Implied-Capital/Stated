"""Annual sales contributions, margins and inventory at a filing cutoff."""

from pathlib import Path

from .api import _pandas
from .features import _source_time
from .returns import _check_frame, _dates, _identities, _numbers

_DRIVERS = ("price", "volume", "mix", "price_mix", "volume_mix",
            "acquisitions", "divestitures", "portfolio", "currency")


def _reports(table, *, segments=False):
    pd = _pandas()
    if isinstance(table, (str, Path)):
        table = pd.read_csv(Path(table).expanduser(), dtype={"cik": str})
    _check_frame(table, "reports", {"date", "cik", "available", "period", "sales", "sales_prior"})
    rows = table.reset_index(drop=True).copy()
    rows["cik"] = _identities(rows.cik)
    rows["date"] = _dates(rows.date, "reports.date")
    if segments:
        _check_frame(rows, "segments", {"segment"})
        labels = rows.segment.astype("string").str.strip().str.casefold()
        repeated = rows[["cik", "date"]].assign(segment=labels).duplicated()
        if labels.isna().any() or labels.eq("").any() or repeated.any():
            raise ValueError("Supply distinct nonblank segment names per CIK and cutoff")
    elif rows.duplicated(["cik", "date"]).any():
        raise ValueError("Supply one annual report per CIK and cutoff")
    if not rows.period.astype("string").str.fullmatch(r"FY[0-9]{4}", na=False).all():
        raise ValueError("Label each annual period FYyyyy")
    times = rows.available.map(lambda t: _source_time({"published": str(t)}))
    rows["available"] = pd.to_datetime(times, utc=True)
    if rows.available.isna().any() or (rows.available.dt.tz_localize(None).dt.normalize() > rows.date).any():
        raise ValueError("Supply a publication timestamp with time zone by each cutoff")
    return rows


def _number(rows, key):
    if key not in rows:
        return _pandas().Series(float("nan"), index=rows.index)
    return _numbers(rows[key], key)


def _bridge(rows, *, segments=False):
    pd = _pandas()

    def number(key):
        return _number(rows, key)

    sales, prior = number("sales"), number("sales_prior")
    base = prior.where(prior > 0)
    growth = sales / base - 1
    effects = {}
    conflict = pd.Series(False, index=rows.index)
    drivers = (*_DRIVERS, "other") if segments else _DRIVERS
    for key in drivers:
        points, dollars = number(key), number(key + "_usd")
        duplicate = points.notna() & dollars.notna()
        conflict |= duplicate
        effects[key] = (points / 100).combine_first(dollars / base).mask(duplicate)
    impact = pd.DataFrame(effects)
    # Some companies report acquisitions as a component of volume. Break
    # that piece out only when the filing explicitly identifies the overlap.
    embedded = number("volume_includes_acquisitions").fillna(0)
    if not embedded.isin([0, 1]).all():
        raise ValueError("Use 1 or 0 for volume_includes_acquisitions")
    embedded = embedded.eq(1)
    conflict |= embedded & (impact.volume.isna() | impact.acquisitions.isna())
    impact["volume"] = impact.volume - impact.acquisitions.where(embedded, 0)
    for combined, parts in (("price_mix", ["price", "mix", "volume_mix"]),
                            ("volume_mix", ["volume", "mix"]),
                            ("portfolio", ["acquisitions", "divestitures"])):
        conflict |= impact[combined].notna() & impact[parts].notna().any(axis=1)
    impact.loc[conflict] = float("nan")
    residual = growth - impact.sum(axis=1, min_count=1)
    two_sides = ((impact.price.notna() | impact.price_mix.notna())
                 & (impact.volume.notna() | impact.volume_mix.notna()))
    status = pd.Series("missing", index=rows.index)
    status.loc[residual.notna()] = "partial"
    status.loc[two_sides & residual.notna()] = "gap"
    status.loc[two_sides & residual.abs().round(12).le(.015)] = "balanced"
    status.loc[conflict] = "overlap"
    return sales, prior, growth, impact, residual, status


def _segment_totals(rows, table, reported):
    """Aggregate only reconciled, non-overlapping portions of the same report."""
    pd = _pandas()
    parts = _reports(table, segments=True)
    keys = ["cik", "date", "period", "available"]
    if "source" in rows and "source" in parts:
        keys.append("source")
    # Use the report's row number for alignment. Never borrow a restatement from a later filing.
    index = pd.MultiIndex.from_frame(rows[keys]).get_indexer(pd.MultiIndex.from_frame(parts[keys]))
    if (index < 0).any():
        raise ValueError("Match each segment to its annual report, period and publication time")
    company = pd.Series(index, index=parts.index)
    sales, prior, _, impact, _, status = _bridge(parts, segments=True)
    totals = pd.DataFrame({"sales": sales, "sales_prior": prior})
    if totals.isna().any().any() or (totals < 0).any().any():
        raise ValueError("Supply nonnegative current and prior external sales for each segment")

    summed = totals.groupby(company).sum().reindex(rows.index)
    # Require an exhaustive partition before computing coverage. Allow for rounding in reported sales.
    reconciled = (reported.gt(0) & (summed - reported).abs().le(reported * .0005)).all(axis=1)
    used = status.eq("balanced")
    covered = totals.where(used, 0).groupby(company).sum().reindex(rows.index)
    base = reported.sales_prior.where(reconciled)

    # Convert point effects back to dollars before aggregating. Do not extrapolate to
    # uncovered sales. Keep mixed effects distinct even when the totals reconcile.
    dollars = impact.mul(prior, axis=0).where(used)
    effects = dollars.groupby(company).sum(min_count=1).div(base, axis=0)
    mixed = ((effects.price.notna() & effects.price_mix.notna())
             | (effects.volume.notna() & effects.volume_mix.notna()))
    state = pd.Series("missing", index=rows.index)
    state.loc[covered.sales_prior.gt(0)] = "partial"
    state.loc[used.groupby(company).all().reindex(rows.index, fill_value=False)] = "complete"
    state.loc[mixed] = "incompatible"
    for problem in ("gap", "overlap"):
        state.loc[company[status.eq(problem)].unique()] = problem
    state.loc[summed.sales.notna() & ~reconciled] = "unreconciled"

    primary = ["price", "volume", "price_mix", "volume_mix"]
    output = effects[primary].add_suffix("_contribution")
    output["coverage"] = covered.sales_prior / summed.sales_prior
    output["current_coverage"] = covered.sales / summed.sales
    output["other_contribution"] = effects.drop(columns=primary).sum(axis=1, min_count=1)
    outside = summed - covered
    output["uncovered_growth"] = (outside.sales - outside.sales_prior) / base
    output["unexplained_growth"] = (
        (reported.sales - reported.sales_prior) / base - output.uncovered_growth - effects.sum(axis=1))
    return output.where(state.isin(["complete", "partial"])).add_prefix("segment_"), state


def revenue_quality(reports, *, segments=None):
    """Derive features from a CSV or frame of consolidated annual disclosures.

    One row contains the current and comparative amounts from a single report.
    Driver inputs are signed percentage points or USD millions (suffix _usd).
    Optional segments use the same fields, one row per external sales segment.
    Growth, contributions and changes in margin are decimal fractions.
    """
    pd = _pandas()
    rows = _reports(reports)

    sales, prior, growth, impact, residual, status = _bridge(rows)

    def number(key):
        return _number(rows, key)

    # A small net change could conceal two large, opposing effects.
    up = impact[["price", "volume"]].clip(lower=0)
    support = up.price + up.volume
    dependence = (up.price / support.where(support > 0)).where(status == "balanced")

    def statements(suffix, revenue):
        gross, cost = number("gross_profit" + suffix), number("cost_of_sales" + suffix)
        total = revenue.where(revenue > 0)
        mismatch = ((gross + cost - total) / total).abs() > .005
        margin = (gross.combine_first(total - cost) / total).mask(mismatch)
        expense = cost.combine_first(total - gross).mask(mismatch)
        inventory = number("inventory" + suffix)
        inventory = inventory.where(inventory >= 0)
        days = 365 * inventory / expense.where(expense > 0)
        return margin, inventory, days, mismatch

    margin, stock, days, bad = statements("", sales)
    old_margin, old_stock, old_days, old_bad = statements("_prior", prior)
    build = stock / old_stock.where(old_stock > 0) - 1
    derived = impact.add_suffix("_contribution").assign(
        sales_growth=growth, unexplained_growth=residual, growth_ex_price=growth - impact.price,
        pricing_dependence=dependence, gross_margin_change=margin - old_margin,
        inventory_growth=build, inventory_sales_gap=build - growth,
        inventory_volume_gap=build - impact.volume, inventory_days_change=days - old_days)
    if segments is not None:
        reported = pd.DataFrame({"sales": sales, "sales_prior": prior})
        totals, segment_status = _segment_totals(rows, segments, reported)
        derived = derived.join(totals)
    stamps = pd.DataFrame({key + "_available": rows.available.where(derived[key].notna()) for key in derived})
    if segments is not None:
        derived["segment_status"] = segment_status
    derived["bridge_status"] = status
    derived["statement_conflict"] = bad | old_bad
    return pd.concat([rows, derived, stamps], axis=1, verify_integrity=True)
