"""Small, reproducible examples from annual filings. Run with python -m stated.examples."""

import argparse
import json
from pathlib import Path

from .api import Feature, _pandas
from .geography import geographic_exposure
from .returns import factor_returns
from .revenue import revenue_quality


_SAMPLES = Path(__file__).with_name("samples")


def suppliers():
    """Sales in USD millions and reported Apple fractions for two suppliers."""
    return _pandas().read_csv(_SAMPLES / "suppliers.csv", dtype={"cik": str})


def drivers():
    """Chemours' statements in USD millions and growth drivers in percentage points."""
    return _pandas().read_csv(_SAMPLES / "drivers.csv", dtype={"cik": str})


def geography():
    """Return the geographic rows and separate income statement totals for six issuers."""
    pd = _pandas()
    rows, statements = [], []
    for report in json.loads((_SAMPLES / "geography.json").read_text(encoding="utf-8")):
        areas, amount = report.pop("areas"), report.pop("sales")
        statements.append(dict(report, sales=amount))
        rows.extend(dict(report, area=area, sales=value) for area, value in areas.items())
    totals = Feature.from_table("sales", pd.DataFrame(statements)).compute("sales")
    return pd.DataFrame(rows), totals


def _supplier_growth():
    data = suppliers()
    sales = Feature.from_table("sales", data)
    apple = Feature.from_table("apple_share", data)
    growth = (sales * (1 - apple)).yoy().compute("growth")
    return data.merge(growth[["cik", "period", "growth"]], on=["cik", "period"], validate="one_to_one")


def simulated_returns():
    """Two invented days with opposite moves for the six companies in geography()."""
    return _pandas().read_csv(_SAMPLES / "simulated_returns.csv", dtype={"cik": str})


def _factors(path):
    rows, totals = geography()
    sales = geographic_exposure(rows, totals, country="China")
    # Keep failed and incomparable readings in the history to clear older exposures.
    sales.loc[sales.basis != "destination", "country_share"] = None
    market = simulated_returns() if path is None else path
    daily = factor_returns(sales, market, feature="country_share", normalize=True)
    print("China sales by destination · daily return per standard deviation of exposure")
    if path is None:
        print("Simulated returns with opposite moves on two days. Exposures come from 10-Ks.")
    else:
        print("Local returns. Only the five example issuers with China sales by destination can match.")
        print("Example cutoffs end in March 2025. The latest exposure carries forward until replaced.")
    table = daily[["date", "eligible", "covered", "used", "factor_return", "incremental_r2", "failure"]].copy()
    for key, fmt in (("factor_return", "{:+.2%}"), ("incremental_r2", "{:.1%}")):
        table[key] = table[key].map(fmt.format, na_action="ignore")
    print(table.fillna("—").to_string(index=False))
    if path is None:
        print("The slopes cancel on average. Exposure still explains part of each day's return differences.")


def add_arguments(parser):
    parser.add_argument("example", choices=["features", "factors"], nargs="?", default="features")
    parser.add_argument("--returns", type=Path, help="local returns CSV for the factors example")


def run(example, returns=None):
    if example == "factors":
        return _factors(returns)
    if returns is not None:
        raise ValueError("Use factors --returns FILE to try your returns.")
    _pandas()
    print("How fast did sales outside Apple grow? (estimated)")
    for row in _supplier_growth().dropna(subset=["growth"]).itertuples():
        print(f"  {row.company} {row.period}  {row.growth:+.1%}")

    print("\nWhat drove sales growth at Chemours?")
    for row in revenue_quality(drivers()).itertuples():
        print(f"  {row.period}  sales {row.sales_growth:+.1%}  price {100 * row.price_contribution:+.1f} pts"
              f"  volume {100 * row.volume_contribution:+.1f} pts")

    rows, totals = geography()
    results = geographic_exposure(rows, totals, country="China")
    print("\nHow much did China contribute to FY2024 sales growth by destination?")
    sample = results[(results.period == "FY2024") & (results.basis == "destination")]
    for row in sample.sort_values("country_contribution", ascending=False).itertuples():
        print(f"  {row.company:18}  China {100 * row.country_contribution:+5.1f} pts"
              f"  elsewhere {100 * row.rest_of_world_contribution:+5.1f} pts  total {row.sales_growth:+6.1%}")
    print("  NVIDIA reports billings and groups China with Hong Kong, so it is excluded.")
    print("\nThe input tables in stated.examples include SEC filing links in the url column.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reproduce the Stated filing examples offline.")
    add_arguments(parser)
    args = parser.parse_args(argv)
    try:
        run(args.example, args.returns)
    except (ImportError, OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
