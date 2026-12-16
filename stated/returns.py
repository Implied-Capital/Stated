"""Join completed feature runs to a user's eligible close-to-close returns, entirely in memory."""

from pathlib import Path

from .api import _cik, _pandas


def _dates(values, name):
    pd = _pandas()
    try:
        dates = pd.to_datetime(values, format="ISO8601")
        if dates.dt.tz is None and dates.notna().all() and dates.eq(dates.dt.normalize()).all():
            return dates.astype("datetime64[ns]")
    except (ValueError, TypeError, AttributeError):
        pass
    raise ValueError(f"Use YYYY-MM-DD dates without times or missing values in {name}")


def _numbers(values, name):
    import numpy as np

    pd = _pandas()
    if pd.api.types.is_datetime64_any_dtype(values) or isinstance(values.dtype, pd.CategoricalDtype):
        raise ValueError(f"Use numeric or boolean values for {name}")
    numbers = pd.to_numeric(values, errors="coerce").astype(float)
    if (values.notna() & ~np.isfinite(numbers)).any():
        raise ValueError(f"Expected finite numbers or blanks in {name}")
    return numbers


def _identities(values):
    # Normalize once per issuer, even for a file with millions of daily observations.
    return values.map({value: _cik(value) for value in values.unique()}).astype(str)


def _check_frame(frame, name, required):
    if not isinstance(frame, _pandas().DataFrame) or not frame.columns.is_unique:
        raise ValueError(f"Supply {name} as a DataFrame with unique column names")
    if missing := required.difference(frame.columns):
        raise ValueError(f"Missing {name} columns: {', '.join(sorted(missing))}")
    if frame.empty:
        raise ValueError(f"No rows in {name}")


def _intervals(returns):
    pd = _pandas()
    if isinstance(returns, (str, Path)):
        returns = pd.read_csv(Path(returns).expanduser(), dtype={"cik": str, "security_id": str})
    _check_frame(returns, "returns", {"date", "cik", "return"})
    if conflict := {"exposure", "cutoff", "evidence_at"}.intersection(returns):
        raise ValueError(f"Rename reserved returns columns: {', '.join(sorted(conflict))}")

    market = returns.reset_index(drop=True)
    market["date"] = _dates(market.date, "returns.date")
    market["cik"] = _identities(market.cik)
    market["return"] = _numbers(market["return"], "return")
    if "security_id" in market:
        ids = market.security_id.astype("string").str.strip()
        if ids.isna().any() or ids.eq("").any():
            raise ValueError("Supply a security_id for every listing")
        market["security_id"] = ids
    if market.duplicated(["date", "security_id" if "security_id" in market else "cik"]).any():
        raise ValueError("Duplicate return for a date and listing. Use security_id for multiple listings per CIK.")
    if "start_date" in market:
        market["start_date"] = _dates(market.start_date, "start_date")
        if (market.start_date >= market.date).any() or market.groupby("date").start_date.nunique().gt(1).any():
            raise ValueError("Supply one start_date strictly before each return date")
    else:
        # The previous market session is shared by all stocks, even if a listing missed a day.
        days = market.date.drop_duplicates().sort_values()
        if len(days) < 2:
            raise ValueError("Include the preceding trading date or supply a start_date column")
        market["start_date"] = market.date.map(days.set_axis(days).shift())
        market = market.dropna(subset=["start_date"])
    return market.sort_values("start_date", kind="stable")


def _evidence_time(stamps, name):
    """A UTC cutoff covers a day, but publication needs a specific instant."""
    from .features import _source_time

    pd = _pandas()
    if isinstance(stamps.dtype, pd.DatetimeTZDtype):
        return stamps.dt.tz_convert("UTC")
    # CSV inputs often repeat the same filing across many dates.
    lookup = {value: _source_time({"published": str(value)}) for value in stamps.dropna().unique()}
    if None in lookup.values():
        raise ValueError(f"Supply publication timestamps with time zones or blanks for {name}")
    return pd.to_datetime(stamps.map(lookup), utc=True)


def align_returns(readings, returns, *, feature=None):
    """Attach the latest completed UTC cutoff strictly before each return's starting close.

    Pass dated readings with feature-specific publication times and a CSV
    path or DataFrame of date, cik, return.
    Rows specify the universe eligible at the start, including missing outcomes.
    Supply start_date explicitly or include every trading date and one initial
    date to anchor the first interval. Multiple listings require security_id.
    """
    pd = _pandas()
    _check_frame(readings, "readings", {"date", "cik"})
    if feature is None:
        candidates = [key for key in readings if key not in ("cik", "date") and f"{key}_available" in readings]
        if len(candidates) != 1:
            raise ValueError("Pass the result of Feature.run() or select one feature with feature='name'")
        feature, = candidates
    stamp = f"{feature}_available"
    if feature not in readings or stamp not in readings or feature in ("date", "cik"):
        raise ValueError(f"Expected {feature} and {stamp} in the feature run")

    values = pd.DataFrame({"cik": _identities(readings.cik),
                           "cutoff": _dates(readings.date, "readings.date"),
                           "exposure": _numbers(readings[feature], feature),
                           "evidence_at": _evidence_time(readings[stamp], stamp)})
    if values.duplicated(["cik", "cutoff"]).any():
        raise ValueError("Expected one feature reading per CIK and cutoff")
    if (values.evidence_at.dt.tz_localize(None).dt.normalize() > values.cutoff).any():
        raise ValueError(f"{stamp} is later than the feature cutoff")
    # A new null or unverifiable observation supersedes an older known value.
    values.loc[values.evidence_at.isna(), "exposure"] = float("nan")
    market = _intervals(returns)
    if not market.cik.isin(values.cik).any():
        raise ValueError("No return CIKs match the feature run. Check the issuer mapping.")
    return pd.merge_asof(market, values.sort_values("cutoff"),
                         by="cik", left_on="start_date", right_on="cutoff", allow_exact_matches=False)


def factor_returns(readings, returns, *, feature=None, controls=(), normalize=False):
    """Fit one equal-weighted cross-sectional slope per date, with an intercept and optional controls."""
    pd = _pandas()
    from .factor_fit import Sample, fit

    panel = align_returns(readings, returns, feature=feature)
    if isinstance(controls, str):
        controls = (controls,)
    controls = tuple(controls)
    if len(set(controls)) != len(controls):
        raise ValueError("Choose distinct controls")
    for key in controls:
        if key not in panel or key in ("return", "exposure", "cik", "security_id", "date", "start_date",
                                        "cutoff", "evidence_at"):
            raise ValueError(f"Supply control {key!r} in a separate column of the returns table")
        panel[key] = _numbers(panel[key], key)
    identity = "security_id" if "security_id" in panel else "cik"
    rows = []
    for date, group in panel.groupby("date"):
        data = group[[identity, "exposure", "return", *controls]].itertuples(index=False, name=None)
        result = fit((Sample(key, x, y, tuple(z)) for key, x, y, *z in data),
                     controls=len(controls), normalize=normalize)
        rows.append(dict(date=date, start_date=group.start_date.iloc[0], factor_return=result.factor_return,
                         eligible=result.eligible, covered=result.covered, used=result.used,
                         incremental_r2=result.incremental_r2, overlap_r2=result.overlap_r2,
                         failure=result.failure))
    return pd.DataFrame(rows)
