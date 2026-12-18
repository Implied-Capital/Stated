"""Validation and normalization shared by the Python DataFrame interfaces."""

import re


def _pandas():
    import pandas as pd
    return pd


def _cik(value):
    text = str(value).strip()
    if not re.fullmatch("[0-9]{1,10}", text):
        raise ValueError(f"Expected a numeric SEC CIK, got {value!r}")
    return text.zfill(10)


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
