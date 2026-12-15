"""Annual sales contributions, margins and inventory at a filing cutoff."""

from pathlib import Path

from .api import _pandas
from .features import _source_time
from .returns import _check_frame, _dates, _identities, _numbers

_DRIVERS = ("price", "volume", "mix", "price_mix", "volume_mix",
            "acquisitions", "divestitures", "portfolio", "currency")


def _reports(table):
    pd = _pandas()
    if isinstance(table, (str, Path)):
        table = pd.read_csv(Path(table).expanduser(), dtype={"cik": str})
    _check_frame(table, "reports", {"date", "cik", "available", "period", "sales", "sales_prior"})
    rows = table.reset_index(drop=True).copy()
    rows["cik"] = _identities(rows.cik)
    rows["date"] = _dates(rows.date, "reports.date")
    if rows.duplicated(["cik", "date"]).any():
        raise ValueError("Supply one annual report per CIK and cutoff")
    if not rows.period.astype("string").str.fullmatch(r"FY[0-9]{4}", na=False).all():
        raise ValueError("Label each annual period FYyyyy")
    times = rows.available.map(lambda t: _source_time({"published": str(t)}))
    rows["available"] = pd.to_datetime(times, utc=True)
    if rows.available.isna().any() or (rows.available.dt.tz_localize(None).dt.normalize() > rows.date).any():
        raise ValueError("Supply a publication timestamp with time zone by each cutoff")
    return rows


def revenue_quality(reports):
    """Derive features from a CSV or frame of consolidated annual disclosures.

    One row contains the current and comparative amounts from a single report.
    Driver inputs are signed percentage points or USD millions (suffix _usd).
    Growth, contributions and changes in margin are decimal fractions.
    """
    pd = _pandas()
    rows = _reports(reports)

    def number(key):
        if key not in rows:
            return pd.Series(float("nan"), index=rows.index)
        return _numbers(rows[key], key)

    sales, prior = number("sales"), number("sales_prior")
    base = prior.where(prior > 0)
    growth = sales / base - 1
    effects = {}
    conflict = pd.Series(False, index=rows.index)
    for key in _DRIVERS:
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
    stamps = pd.DataFrame({key + "_available": rows.available.where(derived[key].notna()) for key in derived})
    derived["bridge_status"] = status
    derived["statement_conflict"] = bad | old_bad
    return pd.concat([rows, derived, stamps], axis=1, verify_integrity=True)
