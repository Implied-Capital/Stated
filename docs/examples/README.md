# Work with documents offline

After [installing Stated](../../README.md#install), run `stated examples`.
It reads small tables included in the package. The inputs are numerical
summaries of earnings calls and annual SEC filings, with a link to the source of each report.
You can change the formulas without any downloads, credentials or model calls.

## How wide was earnings guidance?

Run `stated examples transcripts` for a local document import and eight real
earnings call summaries. [Bring your own transcripts](transcripts.md) to
extract guidance ranges with citations and compute their relative width.

## Where did sales growth come from?

[Applied Materials](https://www.sec.gov/Archives/edgar/data/6951/000000695124000044/amat-20241027.htm) grew sales by
2.5% in FY2024. Shipments and services in China contributed 10.8 percentage
points. Everywhere else combined subtracted 8.3 points.

```python
from stated import geographic_exposure
from stated.examples import geography

areas, totals = geography()
sales = geographic_exposure(areas, totals, country="China")
cols = ["company", "country_share", "country_contribution",
        "rest_of_world_contribution", "sales_growth"]
print(sales.loc[sales.period == "FY2024", cols].round(4).to_string(index=False))
```

Check the arithmetic in USD millions. Sales in China rose from 7,247 to
10,117. Sales elsewhere fell from 19,270 to 17,059. Divide both changes
by the same 26,517 in prior worldwide sales. Both contributions are signed
fractions of that base. `country_share` uses current worldwide sales instead.

Five companies attribute revenue by shipping destination or service
location. NVIDIA uses billing addresses and combines China with Hong Kong.
Its China share stays missing. Try `country="Singapore"` or
`country="China (including Hong Kong)"` to match those reported rows.
KLA breaks out China but groups the U.S. inside North America, so the
China comparison works even though its U.S. share is unknown.

```python
# Inspect the source rows and links for the two periods.
reports = areas.query("company == 'Applied Materials' and period in ['FY2023', 'FY2024']")
print(reports.pivot(index="area", columns="period", values="sales"))
print(reports.url.unique())
```

The [geographic sample](../../stated/samples/geography.json) includes 19
10-Ks. The `sales` field comes from consolidated revenue, separately from
the geographic table. We checked the printed units and assigned a common
destination label to ship-to disclosures, including descriptions that
also mention customer location. Each cutoff is the quarter end after
publication. The sample was selected for illustration and contains no
historical index membership. [Extract your own tables](../python-api.md#extract-a-table-from-each-filing)
to get passage-level citations.

### Optional factor analysis

Run `stated examples factors` to use those China shares as
exposures. The [factor guide](../factors.md#try-a-factor-with-real-exposures)
shows a two-day example with invented returns and how to substitute
your own data. No stock price data is bundled.

## Did sales outside Apple grow?

```python
from stated import Feature
from stated.examples import suppliers

data = suppliers()
sales = Feature.from_table("sales", data)
apple = Feature.from_table("apple_share", data)
other = sales * (1 - apple)
result = other.yoy().compute("growth")
comparison = data.merge(result[["cik", "period", "growth"]], on=["cik", "period"])
print(comparison.dropna(subset=["growth"])[["company", "period", "growth", "url"]])
```

In FY2025, estimated sales outside Apple fell 10.3% at Cirrus Logic and
rose 4.1% at Skyworks. Both companies moved the opposite way on total
sales. Try `sales.yoy()` in the same calculation to see the difference.
The [supplier figures](../../stated/samples/suppliers.csv) use USD millions
and rounded customer shares, so the amounts are estimates.

## Did higher prices offset lower volume?

```python
from stated import revenue_quality
from stated.examples import drivers

report = revenue_quality(drivers())
print(report[["period", "sales_growth", "price_contribution", "volume_contribution",
              "growth_ex_price", "inventory_days_change"]].round(3))
```

[Chemours](../../stated/samples/drivers.csv) reported 7.1% sales growth in
FY2022. Price added 19 points and volume subtracted 5. Removing price leaves
−11.9%, including currency, portfolio changes and rounding. The input table
uses USD millions and signed percentage points. The output expresses growth
and contributions as fractions. [Use your own statements or segment tables](../python-api.md#what-drove-revenue-growth).
