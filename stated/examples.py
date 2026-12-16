"""Small, reproducible examples from annual filings. Run with python -m stated.examples."""

import json
from pathlib import Path

from .api import Feature, _pandas
from .geography import geographic_exposure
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


def main():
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


if __name__ == "__main__":
    main()
