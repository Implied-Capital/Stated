# Python API guide

[Back to Stated](../README.md)

[Your documents](#bring-your-own-documents) · [Offline examples](examples/README.md) · [Preview](#preview-a-feature) · [Run](#estimate-and-run-a-feature) · [Derive](#derive-features) · [Tables](#extract-a-table-from-each-filing) · [Geography](#where-did-growth-come-from) · [Pricing and volume](#what-drove-revenue-growth) · [Peers](#compare-growth-by-business-mix) · [Factors](factors.md)

### Lower-level APIs

[Records](#try-the-record-store) · [Links](#connect-existing-records) · [Sources](#ingest-source-text) · [Citations](#cite-evidence) · [Contribute](#contribute-several-records-at-once) · [CCH](#add-document-context) · [Reranking](#rerank-document-evidence) · [RSE](#retrieve-evidence) · [Record types](#what-the-graph-remembers)

## Bring your own documents

Give each document a stable subject, the date
it became available, and its text. This example uses two sentences from [Cisco’s prepared remarks](examples/transcripts.md#load-your-files).

```python
import pandas as pd
from stated import Documents

calls = Documents("earnings call", db="product-orders.sqlite")
data = pd.DataFrame([
    {"subject": "Cisco", "available": "2025-02-12", "text": "Q2 product orders were up 29% year-over-year."},
    {"subject": "Cisco", "available": "2025-05-14", "text": "Q3 product orders were up 20% year-over-year."},
])
print(calls.add(data))
print(calls.search("orders", as_of="2025-03-31")[["title", "text"]])
```

Only the first call is visible in March. Import and keyword search run locally,
without a model, credentials or the SEC catalog. `add` returns the number
of new documents. Repeating an import adds zero. A bad row rolls back that batch.

- Supply a DataFrame or a local CSV. Use either `text` or `path` for the whole
  batch. Files can be UTF-8 text or Markdown, optionally gzipped. Relative
  paths resolve from the CSV's folder or, for a DataFrame, the working directory.
  Only load trusted manifests. A path instructs Stated to read a local file.
- Use `subject` for your own stable string ID, or `cik` for an SEC issuer.
  Stated reuses an existing entity with the same ID. Optional columns are
  `company` (label for new entities), `title`, `publisher` and `url`.
  Use `author_id=` on `add` to identify the loader.
- Use the date that **this text** became available. A transcript can arrive
  days after a call. Use YYYY-MM-DD or a timestamp with a timezone. Timestamps
  are converted to UTC. Date-only inputs have no precise release time.
  Supply distinct availability times for multiple releases of one type for
  the same subject. A conflicting release at the same instant is rejected.
- Stated stores the text and search index in the database. Sources default
  to `redistributable=false`. Layer export withholds source text and passages.
  Keep databases, metadata, quotes and any outputs that contain restricted
  information private.

### Read your own documents

Pass the collection to `Feature` or `TableFeature`. Stated picks the newest
matching document available by the end of each UTC day. A newer news article
in the same database cannot replace an earnings call. The example uses the
two excerpts above. Use `subjects` for your own IDs or `ciks` for CIKs.

```python
from stated import Feature

orders = Feature(
    "order_growth",
    "What year-over-year change in product orders did management report? "
    "Use signed percentages, 5 for 5% growth. Return null if missing.",
    float, units="percent", documents=calls,
)
plan = dict(subjects=["Cisco"], start="2025-01-01", end="2025-06-30")
print(orders.estimate(**plan))  # Two readings, no model calls so far
```

**Check your data permissions before running the next block.** Preview and
run send selected excerpts, the question and subject information to Claude
Code (Haiku 5.5) using your account. Charges can apply. No filing catalog or
OpenRouter key is required. Stated searches long local documents with BM25
and Relevant Segment Extraction on your machine. Include terms that actually
appear in the text. Search can miss a passage, and a model can misinterpret it.

```python
sample = orders.preview(subjects=["Cisco"], as_of="2025-03-31")
print(sample[["order_growth", "evidence"]])
readings = orders.run(**plan)
print(readings[["subject", "date", "order_growth"]])  # March +29, June +20
```

Import the history before running. Completed dates are reused even if you
later add an older document. Use a fresh feature name to recompute them.
A scheduled reading carries forward until a newer matching document arrives.
Use pandas for calculations by `subject`. For Stated's period joins, reductions
and factor tools use CIKs, matching periods and timezone-aware timestamps.
A date alone leaves precise availability missing.

## Preview a feature

Sign in to Claude Code and set
`OPENROUTER_API_KEY` for long filings. The [filing guide](cli.md#read-one-filing)
covers what the search service logs and which providers receive excerpts.

```python
from stated import Feature

prices = Feature("raised_prices", "Did management report raising selling prices "
                 "in the latest period? Return null if the report is silent.", bool)
sample = prices.preview(tickers=["AAPL", "MSFT", "GOOG"], as_of="2025-06-30")
print(sample[["company", "raised_prices", "explanation"]])
for citation in sample.evidence.iloc[0]:
    print(citation["published"], citation["url"], citation["quote"])
print(sample.attrs["usage"])
```

Preview uses the same Haiku request and citation checks as a filing run. It
leaves the graph unchanged, so edit your question and try again. Each preview
can incur charges. Usage includes the reader's reported cost and excludes search.

- Use `db=path` on the feature to choose a research file. Otherwise Stated uses
  `STATED_DB`, an existing local `research.sqlite`, then `~/Stated/research.sqlite`.
  A missing file starts from the published catalog. Existing files stay at their
  installed version until you run [pull](base-layer.md#keep-it-current).
- Pass `tickers=` or `ciks=`. Tickers select issuers by the latest visible filing
  with ticker labels at the cutoff (default today in UTC). An ambiguous or missing
  symbol stops the preview before calling Haiku. Use SEC CIKs for stable identities.
- Choose `bool`, `float`, `int` (nonnegative counts), `datetime.date` or `str`
  with `categories=`. Numeric features accept `min`, `max` and `units`.
  Unknowns stay missing. The newest 10-K or 10-Q supplies the evidence.
  Set `forms=("10-K",)` to restrict the search to annual reports.

## Estimate and run a feature

Use the preview above to estimate reader cost, then run the same selection.
An estimate consults local filing dates and completed work. It makes no model
calls and saves no definitions. A pending cutoff can reuse a saved
reading or check from before the requested range. The estimate counts a new
reading when a newer eligible document appears or a saved reading expires.
Empty search results, expiries on future answers and retries can change the count.
The dollar figure uses mean reported cost per preview call. It excludes retrieval
and can differ from subscription charges. Without a priced sample it is `None`.

```python
plan = dict(tickers=["AAPL", "MSFT", "GOOG"], start="2025-01-01", end="2025-06-30")
print(prices.estimate(**plan, sample=sample))
df = prices.run(**plan)
print(df[["cik", "date", "raised_prices", "raised_prices_available"]])
print(df.attrs["usage"])
```

- **Dates.** The range is inclusive. The default end is today in UTC.
  `frequency="quarterly"` selects calendar quarter ends. `monthly` selects
  month ends, `weekly` repeats the start weekday and `daily` includes weekends.
- **Companies.** Tickers select a fixed group of issuers as of `end`. Stated
  follows those issuers back by stable IDs across ticker changes. Use `ciks=`
  for a fixed list of SEC filers. Multiple symbols of one issuer give one series.
  `universe="catalog"` selects every company with a CIK in this workspace.
  This can be a large run. Estimate first.
- **Historical membership.** The catalog covers former and current Russell 1000
  constituents but does not publish the membership on each date. Pass your own
  DataFrame to select only the (date, CIK) pairs that should be read and returned.
  Supply one row per eligible cutoff, using ISO dates or pandas timestamps.
  Stated ignores off-schedule rows and never fills membership forward.

```python
import pandas as pd

members = pd.DataFrame({"date": ["2025-03-31", "2025-06-30"],
                        "cik": ["0000320193", "0000789019"]})
df = prices.run(universe=members, start="2025-01-01", end="2025-06-30")
```

Each row includes the company's CIK, name, cutoff and typed value. The
`_as_of` column dates the current version, `_checked` reports its last
confirmation and `_available` is the UTC time of its latest supporting
evidence when known. For missing evidence, expect a missing value.
See [reviewing the evidence](features.md) for the graph and export details.

The first run saves the procedure and schedule. Use a new name if you change
the question, type, filing selection or schedule. Runs process four companies
in parallel by default (`workers=1` to `32`) and print progress to stderr
unless `progress=False`: first the cutoffs pending and about how many documents
there are to read, then a rough time left as cutoffs finish. Each company's dates run in order. A failed run
raises an error with the number of pending dates. Rerun the same call to
finish the work. Completed dates stay in the returned table.

## Derive features

Combine saved numeric, count or boolean features with constants and local
tables using `+`, `-`, `*` and `/`. Use the original `Feature` after a run or
load it by key in a new session. For example, if quarterly growth is a fraction,
this gives acceleration in percentage points.

```python
growth = Feature.saved("organic_revenue_growth")
acceleration = 100 * (growth - growth.lag(1))
changes = acceleration.compute("change_pp", as_of="2026-06-30")
print(changes.dropna(subset=["change_pp"]).iloc[0].inputs)
```

- Ask the reader to set `period` to a label like `FY2025` or `FY2025Q1`. Stated
  recognizes “fiscal 2025” and “fiscal year 2025” too. Calendar years and
  quarters (`CY`) stay separate. Unknown periods cannot be joined or lagged.
- `Feature.from_table("sales", data)` accepts a DataFrame or local CSV path.
  Include `cik`, `period`, `sales` and `available` (an ISO timestamp with time
  zone). Give each revision its own release timestamp. Keep units consistent.
- `compute` reads all saved issuers through the inclusive UTC cutoff (default
  today). It emits a row on each input release or saved reading date, including
  missing results. Repeated checks of unchanged readings add no rows.
  A revision updates the calculation for the newest known period, beginning
  on the revision date. `lag(n)` counts periods, including gaps. `yoy()` returns
  fractional growth over one year. A missing operand or zero divisor yields null.
- `inputs` holds the readings and citations or one-based data row numbers.
  The output’s `_available` timestamp tracks the latest supporting evidence
  when known. Use the row’s `date` as the cutoff for [returns](factors.md#bring-your-own-returns).
  Imports and expressions stay in memory. Computing them makes no model calls
  and writes nothing to the research file.

### Combine extracted features

For two annual features measured in USD millions and people, respectively,
the following gives growth in revenue per year-end employee. Ask for a
consistent headcount definition across years. An issuer reporting only
full-time equivalents may need a separate series.

```python
revenue = Feature.saved("annual_net_sales")
employees = Feature.saved("reported_employees")
per_employee = 1_000_000 * revenue / employees
growth = per_employee.yoy().compute("revenue_per_employee_growth")
```

### Measure business concentration

For a saved allocation over a fixed list of categories, `Feature.shares`
reads the individual shares in effect on each reading date. For example,
two equally sized businesses score 0.5 and a single business scores 1.

```python
mix = Feature.shares("business_mix")
concentration = (mix ** 2).sum()
df = concentration.compute("concentration")
effective_lines = (1 / concentration).compute("effective_lines")
```

Stated requires full coverage and normalizes rounding differences of at most
half a percentage point. A partial or unknown allocation gives a missing result.
Each input's `members` contains the active records with their original shares
and citations. `Feature.saved("business_mix")` reads just the reported coverage.
You can name the axis with `axis="business_line"` in both `shares` and `sum`.
Sum one allocation before combining it with another.

## Extract a table from each filing

Use `TableFeature` when a filing can have a different number of rows each
year. For example, a company can start reporting sales in a new country.

```python
from stated import TableFeature

geo = TableFeature(
    name="geographic_revenue",
    question=(
        "Annual sales by geographic area, revenue by country, United States, "
        "China, international.\n\n"
        "Read the latest fiscal year's consolidated external sales from one "
        "complete geographic table. Copy the finest non-overlapping areas, "
        "retaining Other groups, using parent region prefixes for ambiguous "
        "labels. Exclude subtotals, assets, product-only or segment-only sales "
        "and adjusted measures. Include the reported worldwide total as Total "
        "even if its row is unlabeled. If no such table or total appears, return "
        "no rows.\n\nCopy each amount exactly as printed in one common unit. Cite "
        "the passage containing that number. No percentages, calculations or "
        "conversions. Keep combined areas intact, e.g. China including Hong Kong. "
        "Use one basis for the entire table including Total. Use headquarters for "
        "customer headquarters, billing for billing address, destination for "
        "shipments, customer for customer location, origin for selling location, "
        "or unspecified if unclear. Cite the stated attribution rule where given. "
        "For unit give the same currency and scale on every row, e.g. USD millions "
        "or USD thousands. If uncertain, leave unit null."
    ),
    columns={
        "area": str, "sales": float, "unit": str,
        "basis": ["headquarters", "billing", "destination", "customer", "origin", "unspecified"],
    },
    key="area",
)
sample = geo.preview(["AMD"], as_of="2025-12-31")
print(sample[["company", "period", "area", "sales"]])
for passage in sample.evidence.iloc[0].get("sales", []):
    print(sample.url.iloc[0], passage["start_byte"], passage["quote"])
plan = dict(tickers=["AMD", "MSFT", "NVDA"], start="2023-01-01", end="2025-12-31")
print(geo.estimate(**plan, sample=sample))
rows = geo.run(**plan)
```

- The key is one column or a list of columns, unique within the reading.
  Keys must be present. Other cells can be missing. Use `str` for free text,
  `float` for amounts, `int` for integers, `bool` or `datetime.date` for ISO dates.
  A list of strings restricts a column to those exact labels.
- The default form is 10-K. The same cutoffs, selectors, costs and resume
  rules as scalar features apply. Each new filing gets one request for the
  whole table and at most one validation retry. Changing the columns or key
  requires a new feature name once saved.
- Every populated cell references one or more passages in `evidence`.
  Stated verifies the source bytes. Check the period, units and interpretation
  yourself. A malformed response cannot save a partial table.
- Each cutoff returns the latest table as a whole. An unknown table has
  one placeholder row with a missing key. Filter these out before counting
  entries. `date` is the cutoff, `as_of` is the reading date and `available`
  is the evidence timestamp. In the graph, `reading` identifies the Variable
  containing the rows and citations. Its scalar value is the number of
  extracted rows, or null if unknown.

### Aggregate and compare table rows

A table reduction turns each saved reading into one number. It returns a
feature you can combine with imported data or other extractions. Stated reads
the graph when you call `compute`. It makes no model requests.

```python
us = geo.sum("sales", where={"area": "United States"})
total = geo.sum("sales", where={"area": "Total"})
us_share = us / total
change = (us_share - us_share.lag()).compute("us_share_change")
print(change.pivot(index="date", columns="company", values="us_share_change"))
```

The filter matches exact labels. A missing table, no matching rows or any
missing amount in the selected rows gives a missing sum. A reported zero
stays zero. Verify that the denominator is the right worldwide total.
`lag()` uses the preceding reporting period, so four quarterly checks of one
10-K still contribute just one annual reading.

For a custom calculation, `geo.reduce(function)` passes a DataFrame with
only the declared columns of one reading. Return a finite number or a
missing value. For example, check the parts against the reported total
before measuring concentration across the reported areas.

```python
def concentration(areas):
    sales = areas.set_index("area").sales
    if "Total" not in sales or sales.isna().any() or (sales < 0).any():
        return None
    total, parts = sales["Total"], sales.drop("Total")
    if total > 0 and abs(parts.sum() / total - 1) <= .001:
        return ((parts / parts.sum()) ** 2).sum()

hhi = geo.reduce(concentration).compute("area_concentration")
```

Each input in `hhi.inputs` includes the saved reading ID and its cited
passages. Use only information available at the cutoff in custom functions.
Concentration depends on the level of grouping. A company that combines
many countries in one region will look more concentrated.

To join two row tables, use `join_tables(rows, costs, on="area")` from
`stated`. Both tables need `cik`, `date`, `period`, `available` and the same
row keys. It matches the exact cutoff and period within each issuer,
drops missing keys, and sets `available` to the later public instant.
Overlapping fields keep `_left` and `_right` suffixes, including evidence.
The default is one-to-one. For different levels of detail, specify
`validate="many_to_one"` or `"one_to_many"`.

### Check geographic revenue exposure

A product sales table can add up while omitting licensing revenue. Check
the worldwide amount against consolidated sales from the same 10-K. This
example uses a separate reading. If you already have consolidated sales,
use `Feature.from_table("sales", data)` and skip `income.run`. Match the
filing's publication timestamp, fiscal year, currency and printed units.

```python
from stated import Feature, geographic_exposure

income = Feature(
    "total_check",
    "Latest full fiscal year consolidated revenue from the income statement "
    "for this entire company. Copy exactly as printed in the source statement "
    "units without converting. Include all revenue sources. No segment or product "
    "subtotals. Label FYyyyy. If the total is unsupported, use null.",
    float, units="as printed", forms=("10-K",),
)
income.run(**plan)
totals = income.compute("sales")
exposure = geographic_exposure(rows, totals, country="Singapore", home="United States")
print(exposure[["company", "date", "status", "basis", "country_share",
                "international_share", "international_change", "area_concentration"]])
```

- Shares are fractions. An area must appear separately. A combined China and
  Hong Kong row leaves China's share missing. The international share is
  one minus the home share. Its change is the difference from the previous
  fiscal year on the same known basis. Multiply by 100 for percentage points.
- Read `basis` alongside every result. [NVIDIA's FY2025 10-K](https://www.sec.gov/Archives/edgar/data/1045810/000104581025000023/nvda-20250126.htm)
  puts Singapore at 18% of revenue by billing address and below 2% by shipment
  destination. `area_concentration` sums squared shares across
  the reported areas. Combining countries into regions increases this measure.
- A status of `ok` means the areas add up and agree with consolidated sales
  within 0.1% of the reported total. For cited readings, each amount must also
  appear in its own passage. These checks can miss a wrong column or label.
  Inspect `rows.evidence` using the current and prior reading IDs.
- Other statuses leave the measures blank. Look for absent data (`missing`,
  `incomplete`), inconsistent labels (`basis`, `overlap`), a missing match
  (`unverified`), an unsupported amount (`citation`), a different consolidated
  total (`scope`) or a sum that fails to reconcile (`gap`).

### Where did growth come from?

A region can lose share while its sales rise. To see what moved the total,
divide each region’s sales change by last year's **worldwide** sales. The
two contributions add up to company growth. Multiply by 100 for points.

```python
parts = ["home_contribution", "international_contribution", "sales_growth"]
changes = exposure[["company", "period", *parts]].dropna().copy()
changes[parts] *= 100
print(changes.round(2).to_string(index=False))
```

Use `country_contribution` and `rest_of_world_contribution` for the same
calculation around the requested country. Each split needs the relevant
country reported separately in both years. `growth_status` explains why
a comparison failed. Check the current table (`unavailable`), previous fiscal
year (`missing_prior`), attribution rule (`basis`) and currency and scale
(`unit`). Without a unit, comparable
shares and changes in share still work. Compare the two original filings
using `url` and `prior_url`. Restatements, acquisitions and exchange rates
can all affect the difference.

For [factor analysis](factors.md#bring-your-own-returns), pass the whole
`exposure` table with `feature="international_share"` or
`feature="international_contribution"`. Keep the missing rows so a failed
check clears an earlier exposure. Restrict the comparison to companies
using a common attribution rule.

## What drove revenue growth?

To read the inputs with Claude Haiku 5.5, select tickers or pass `ciks=[1627223, 21665]`.
This uses the [filing reader](cli.md#read-related-numbers-together) and can incur
ranking and model charges. Each calendar quarter end through `end` gets the
newest 10-K filed since `start` or the previous cutoff. Quarters without a new
report contribute no row. Running it again resumes the saved readings.

```python
from stated import extract_revenue, revenue_quality

reports = extract_revenue(["CC", "CL"], start="2022-01-01", end="2024-12-31")
df = revenue_quality(reports)
print(df[["company", "period", "sales_growth", "price_contribution", "volume_contribution"]])
```

The reader searches for management's sales discussion, income statements and
balance sheets. The fields share one request per filing, with one validation
retry. Each row includes the filing URL and a map from input names to saved
reading IDs in `evidence`. Inspect the cited text with
`store.read(reading_id).attributes["citations"]` in a `RecordStore` on the
same database. Use `db=path` to select a different research file.

On new readings Stated can supplement a misplaced citation from the same
excerpts without another request. It looks for both sales amounts on one
sales line or the full set of reported effects together with price and
volume labels. Both the original and supplemental passages are saved.
Some sales tables use “Flat” or a dash with a percent sign for zero. The
reader checks the corresponding row or total column label. Previously
saved readings keep their original citations.

`excluded` lists readings withheld from the result because the fiscal label,
source or numeric magnitude could not be matched, or acquisition figures
conflicted. The original readings remain in the workspace. The magnitude
check allows conversions to millions and can miss rounded numbers or accept
an unrelated figure. Check units, signs, scope and overlapping effects in the
filing before relying on the result.

### Calculate from your own data

Use `revenue_quality` on a CSV path or DataFrame. Take both years from the same
consolidated annual report, including any restated comparatives. For example,
[Chemours' 2022 10-K](https://www.sec.gov/Archives/edgar/data/1627223/000095017023002467/cc-20221231.htm)
shows the sales breakdown under Net Sales and inventories under Current Assets.

```python
import pandas as pd
from stated import revenue_quality

reports = pd.DataFrame([dict(
    cik=1627223, date="2023-03-31", period="FY2022", available="2023-02-10T21:06:58Z",
    sales=6794, sales_prior=6345, gross_profit=1616, gross_profit_prior=1381,
    inventory=1404, inventory_prior=1099, price=19, volume=-5, portfolio=-4, currency=-3,
)])
df = revenue_quality(reports)
print(df[["sales_growth", "growth_ex_price", "gross_margin_change", "inventory_days_change"]])
```

Sales rose 7.1%. Removing the 19 percentage points attributed to pricing
leaves −11.9%, including volume, currency, portfolio changes and rounding.
Gross margin rose 2.0 points while year-end inventory rose 27.8%.

Supply one row per `cik` and UTC cutoff `date`, with a fiscal `period` like
`FY2022`, a time-zoned publication timestamp `available`, `sales` and `sales_prior`.
Keep missing numbers blank. Add a filing URL or reading IDs for review.
The output preserves input columns and adds decimal fractions (0.01 for
one percentage point) and publication times for use with
`align_returns(df, returns, feature="pricing_dependence")`.

- **Sales drivers.** Use signed percentage points of annual sales growth for
  `price`, `volume`, `mix`, `acquisitions`, `divestitures` and `currency`.
  Alternatively, use a suffix like `price_usd` for dollar effects. All statement
  amounts and dollar effects use USD millions. Stated divides dollar effects by
  prior sales. Use the contribution to sales growth, never unit growth or an
  average selling price change alone. Use `price_mix`, `volume_mix` or net
  `portfolio` for inseparable effects. If total volume explicitly includes
  the acquisitions figure, set `volume_includes_acquisitions=1` to subtract it
  from volume before adding it separately.
- **Reconciliation.** Each `*_contribution` keeps its sign. `unexplained_growth`
  is sales growth less disclosed contributions. A `balanced` bridge has both
  price and volume (either may include mix) and a residual within 1.5 points
  to allow for rounding. This arithmetic check cannot establish correct scope.
  `gap` exceeds that tolerance, `partial` lacks a side, `missing` lacks a
  comparison or drivers, and `overlap` suppresses conflicting contributions.
- **Pricing dependence.** For balanced rows with separate price and volume,
  divide positive pricing by the sum of positive pricing and positive volume,
  treating declines as zero. The result is missing if neither rose. A value of
  1 means pricing provided all the positive support from these two drivers.
- **Margins and inventory.** Supply optional `gross_profit`, `cost_of_sales` and
  `inventory` with matching `_prior` fields. Either profit or cost suffices.
  A discrepancy above 0.5% of sales flags `statement_conflict` and suppresses
  margin and inventory days changes. `inventory_days_change` compares year-end
  inventory divided by annual cost of sales times 365. `inventory_sales_gap`
  and `inventory_volume_gap` subtract sales growth and the volume contribution,
  respectively, from inventory growth. Inventory values also reflect costs,
  acquisitions and timing. A widening gap alone cannot establish weak demand.

### Derive growth from segment disclosures

[U.S. Steel’s 2024 10-K](https://www.sec.gov/Archives/edgar/data/1163302/000116330225000018/x-20241231.htm)
reports the effects of price and volume for each major business. Use external
sales from the same filing to weight those effects. Supply the segments as
a DataFrame or CSV. `extract_revenue` reads consolidated figures only.

```python
import pandas as pd
from stated import revenue_quality

filing = dict(cik=1163302, date="2025-03-31", period="FY2024", available="2025-01-31T17:17:51Z")
company = pd.DataFrame([dict(filing, sales=15640, sales_prior=18053)])
parts = pd.DataFrame([
    ("Flat-Rolled", 9604, 10744, -2, -8,  0, -1),
    ("Mini Mill",   2070,  2223, -3, -5,  1,  0),
    ("USSE",        2983,  3525, -7, -8,  0,  0),
    ("Tubular",      970,  1551, -30, 0, -7,  0),
    ("Other",         13,    10, None, None, None, None),
], columns=["segment", "sales", "sales_prior", "price", "volume", "mix", "other"]).assign(**filing)
df = revenue_quality(company, segments=parts)
print(df[["segment_status", "segment_coverage", "segment_price_contribution", "segment_volume_contribution"]])
```

The four businesses cover 99.94% of prior sales. Price contributed −5.50
percentage points and volume −6.94 points to company growth. The remaining
business has no breakdown, so `segment_status` is `partial`.

- Include every business exactly once, even those without a breakdown.
  Match CIK, cutoff, fiscal year and publication instant. If both tables
  include `source`, use the same ID. Keep your input rows and citations
  to trace each result.
- Use the same driver fields as above, now relative to each segment’s prior
  sales. Use `other` or `other_usd` only for additional quantified effects.
  Stated converts contributions to dollars, adds them across balanced
  segments and divides by prior **company** sales. It leaves direct
  disclosures unchanged. Keep average price effects that include mix in
  `price_mix`. Exclude unit growth rates and effects that bundle unrelated drivers.
- `complete` covers every segment. For `partial`, check `segment_coverage`
  and `segment_current_coverage` for the shares of prior and current sales
  covered. The remaining businesses contribute `segment_uncovered_growth`.
  Other reported drivers on covered sales add up to `segment_other_contribution`.
  The residual including rounding is `segment_unexplained_growth`.
- Segment outputs stay blank if neither side can be paired (`missing`),
  price or volume is combined with mix for only some covered segments
  (`incompatible`), or a segment has a `gap` or `overlap`. If external
  sales fail to match either company total within 0.05%, the result is
  `unreconciled`. Individual segment gaps cannot cancel each other out.

## Compare growth by business mix

At the November 30, 2026 cutoff, [WESCO](https://www.sec.gov/Archives/edgar/data/929008/000092900826000029/wcc-3q2026earnings.htm)
reported 16.6% organic growth. Its distribution peers grew 12.2%. Weighting
both distribution and networking peers by WESCO’s [estimated business mix](https://www.sec.gov/Archives/edgar/data/929008/000092900826000008/wcc-20251231.htm)
raised the benchmark to 22.9%. The gap changed from +4.4 to −6.3 percentage
points. Seven of eight networking peers used unadjusted growth, so inspect
the basis of comparison. In our catalog snapshot, 381 of 1,041 issuers had
a comparison. The most common exclusion was too few peers.

`mix_adjusted_growth` reads the [published features](features.md#read-a-published-release)
`organic_revenue_growth` and `business_mix` and the local filing catalog.
Supply one UTC cutoff or several ISO dates to reuse the same data. It defaults
to today. Use `db=path` to select another research file.

```python
from stated import mix_adjusted_growth

df = mix_adjusted_growth(["2026-08-31", "2026-11-30"])
print(df.groupby(["date", "status"]).size())
row = df.loc[df.status == "ok"].iloc[0]
print(row.company, 100 * row.excess_growth, "percentage point gap to peers")
for line in row.lines:
    print(line["line"], line["share"], line["growth"], len(line["peers"]))
```

- **Timing.** Each issuer enters the panel at its first saved growth reading.
  Stated uses the latest quarter known by the cutoff, including revisions and
  missing readings. The fiscal label must map to a unique quarter end in a
  public 10-Q or 10-K. This can delay an 8-K reading. Quarter ends may be at
  most 135 days old and differ by at most 35 days between peers.
- **Inputs.** A complete business mix remains in effect until updated. By
  default, the comparison includes company-reported and assembled organic growth
  plus unadjusted growth where no adjustment was identified. Set
  `bases=("company_reported", "assembled")` for a narrower sample. Partly
  adjusted readings require explicitly including `"partly_adjusted"` in `bases`.
- **Peers.** For each business line, exclude the target. Weight each peer's
  whole-company growth by its own revenue share in that line. This approximates
  line growth, so diversified peers can bring in unrelated businesses. Require
  five peers with shares summing to at least 3 (three fully specialized firms'
  worth of exposure). Each line reports its weighted median and weighted
  median absolute deviation (`mad`). If any line lacks support, the benchmark
  stays missing. Check `status` for the reason.
- **Output.** `peer_growth` blends the line medians using the target's revenue
  shares. `primary_growth` uses just its largest line. `excess_growth` is
  `growth - peer_growth` in decimal units. Each row and its peers carry
  `growth_id`, `mix_id` and `filing_id` for `RecordStore.read`. Lines and peers
  include the underlying `member_id`. The `excess_growth_available` timestamp
  tracks the latest supporting evidence. Use the snapshot `date` for timing
  with [returns](factors.md#bring-your-own-returns). A new peer report can
  change the comparison even when the target’s own growth is unchanged.

## Review saved readings

`prices.review()` opens a local, read-only table of the last completed run on
this Feature object. The selection stays in memory. Recreating the Feature
with the same definition opens all its saved observations. A preview alone
leaves nothing to review. To browse the workspace, run `stated ui`.

Select a cutoff or click a date heading to sort by value. Coverage is the share
of recorded readings with a known value on that date. The distribution uses
all known values at that cutoff, even while you filter or page through the table.
For numeric features with at least four known values, P25 and P75 are the
25th and 75th percentiles. For categories and booleans, percentages exclude
unknowns.

Search by company name or CIK. Click a cell to inspect the explanation and
source passages. Confirmations open the original reading. **Unknown** means
the reading was inconclusive. A dash means there is no observation for that
company and date in the selection. Filter by **Unknown** or **No reading** to
inspect those cases separately. Click a company for its full history,
including dates outside the selection.

In scripts the server runs until interrupted. In notebooks use a background
thread and close it when finished.

```python
viewer = prices.review(block=False)
# Later, when finished with the tab
viewer.shutdown()
viewer.server_close()
```

The viewer prints its loopback address. Pass `open_browser=False` to open it
yourself or `port=8765` to choose the port. Review makes no model calls.
Opening evidence can fetch the source text from the base service.

The lower-level examples below build on the same `research.sqlite` database.

## Published features

`RecordStore.import_release(directory, cik=None, dry_run=False)` loads [published readings](features.md#read-a-published-release) into a writable workspace over the `base` layer. Use an unrestricted store: the loader checks each row at its own date. Supply a ten-digit CIK for company JSON, or install the `published` extra for all rows from Parquet. A dry run returns coverage, identity checks and the total text size without reading filing text. An import also returns counts of Variables added and unchanged, including basis values, members and retirements. For these values, `feature_values` reports the publisher's `written` timestamp. The record's `updated_at` remains the local write time.

## Try the record store

From this checkout, use Python 3.12+ linked against SQLite 3.45+ with FTS5 enabled. SQLite 3.51.3 and later also carry the fix for a rare [WAL-reset bug](https://sqlite.org/wal.html). The library has no required third-party runtime dependencies.

```python
from stated import RecordStore

with RecordStore("research.sqlite", as_of="2024-06-28") as db:
    first = db.create("Finding", text="Ramp expected in June", author_id="alice")
    second = db.update(first.id, text="Ramp delayed to September", author_id="bob")
    assert db.read(first.id) == second
    print(second.updated_at)
```

Run tests from the repository root with `python -m unittest discover -s tests -v`.

All table, index and trigger definitions live in [stated/schema.sql](../stated/schema.sql).

Each record has a stable ID and kind, current text, JSON attributes, the last editor's `author_id`, the creator's `created_by` (which edits never change), a database-assigned UTC `updated_at` timestamp, and `as_of`, the date its contents are as of: the cutoff the writer worked at, or else the date of the write. Updates replace text and attributes in full; omitted attributes become `{}`. `patch(id, author_id=..., text=None, attributes=None, remove=(), citations=None)` changes only what it names. It optionally replaces the text, sets or replaces the given top-level attributes (values are replaced whole, not merged), deletes the keys in `remove` (absent keys are ignored), and resolves `citations` as `update` does. It reads and writes the current record in one transaction, so patches to different attributes are all kept, and the last committed patch wins for the same key. A patch that names nothing, or both sets and removes the same key, raises `ValueError`. Missing references raise `KeyError`. Invalid SQL-constrained fields raise `sqlite3.IntegrityError`. Returned metadata is a detached copy; changing it does not update the database.

A change to what a Variable says as of a date is not an edit but a new version. When `patch` or `update` would give a Variable that has a value or a `formula` a different one, or would retire it (`retired: true`) or bring it back, the record is left as it is and a new Variable is written with the new contents, stamped with the day (or the cutoff), linked `updates` the current one and carrying its outgoing links other than its own `updates` and `supersedes`; the call returns that new record, whose `id` differs. The earlier version keeps its value and its date, so the model's inputs can be read as they stood on any date and a past decision reviewed. Setting a value or a formula where there was none, and changing text or other attributes, edit in place as before. The cutoff rule does not stop a version, since nothing is edited.

## Point-in-time reads

`RecordStore(path, as_of="2023-02-24")` opens the store at a cutoff date. Every read then sees only what a reader on that date could have seen, and every write is stamped with that date. A Finding, Model or Variable, and any link to or from one, is written only by a store opened at a cutoff: a feature run, or code that opens the store as of the date its record describes. A store without a cutoff takes what loaders bring (Entities, Sources, their text and passages, and the links between them) and raises `ValueError` for the rest. The `record_visibility` view in the schema says when each record is first seen:

- a Source from its publication date, `attributes.published`, which must start with a `YYYY-MM-DD` date; a Source without one is never seen at any cutoff;
- a page Stated fetched itself (`attributes.retrieved_at`, the time `ingest --url` records) from the day it was fetched, when that is later than its publication date or it has none: the text is what the page said that day, whatever date the page is given;
- an Entity written without a cutoff always, as reference data a loader brought; one a run wrote at a cutoff from that cutoff, like everything else the run wrote, so a company or product first recorded at a 2025 cutoff does not exist for a reader in 2021;
- every other record from its stamp, `as_of`, the cutoff it was written at. A Finding is no exception, whatever it cites: the document was public on its own date, but which of its facts a session chose to record is something only that session's date knew;
- a link from the latest of its stamp and the dates its two ends are seen from.

`seen_from(record_ids)` returns that date for each record found, by full ID: an empty string for an Entity that is always seen and `None` for a Source with no publication date.

This is a filter on evidence dates and stamps, not a reconstruction: earlier contents are not kept. The store defines the views again on each connection, as temporary views found before the stored ones, so a file created with an earlier rule is read by this one and nothing in the file is rewritten. Reads of a record, link or Source the cutoff hides raise `KeyError` saying so, as does a write at a cutoff that would cite or link one; `search_records`, `search_documents`, `list_records`, `list_links`, `connections`, `expand`, `cited_by`, `relation_usage` and the model checks leave hidden rows out. `as_of` must be a `YYYY-MM-DD` date or `None`.

`RecordStore(path, read_only=True)` opens a database that already exists for reading alone, with or without a cutoff. Every read works as in any other store. A write raises `PermissionError` before it begins, and SQLite itself refuses any change through the connection (`PRAGMA query_only`), so the guarantee does not rest on each method remembering to check. A path with no database raises `ValueError` and creates nothing. It is what a session that only answers questions is given: it sees what the store's other sessions commit, and adds nothing.

What a reader at a date sees is not rewritten from another date. A record or link written at a cutoff (its `as_of` is earlier than the date of its `updated_at`) can be edited only by a store opened at that cutoff, and one written without a cutoff only by a store without one; `update`, `patch`, `update_link`, `patch_link` and `merge` raise `ValueError` otherwise, saying to add a record and link it `updates` or `supersedes`. An edit without a cutoff of a Source or Entity written without one restamps it to the day. An Entity follows the rule like any other record: one a loader wrote is edited only without a cutoff, and one a run wrote only at its cutoff. A row written at a cutoff that is the day of the write cannot be told from one written without a cutoff, and is treated as that. At a cutoff, `create("Source", ...)`, `ingest_source` and edits of a Source require `attributes.published`, a date on or before the cutoff, and refuse an `attributes.retrieved_at` after it. `read_document_context` returns `None` and `search_documents` segments carry no `document_context` at a cutoff: a summary is written on the day it is generated, whatever its document's date.

## Layers

Every record and link belongs to a **layer**, reported as `layer` on `Record` and `Link`. A new database has one layer, named by `RecordStore(path, layer="workspace")` when the file is created and ignored afterwards; `layers()` lists the layers as `Layer(name, version, writable)` objects, the workspace's own first. Writes always go to the workspace's own layer, the only writable one. Records and links in any other layer are copies of a graph published elsewhere: editing them raises `sqlite3.IntegrityError`, and rows never move between layers. Build on them instead, with your own records and links, which may point at records in any layer in either direction. Your records and links may point at attached records in either direction.

`start_own_layer(name="workspace")` gives a published layer file opened as the database a writable layer, so the file becomes a workspace built on the layer it holds; it returns whether one was added. That is how a research folder starts from the [base layer](base-layer.md), which is too large to attach.

`export_layer(path, version=...)` publishes the workspace's own layer: it copies its records, links, source text, passages and document context verbatim into a new Stated database at `path`, whose single layer is sealed (`writable` false) and carries `version`, `content_sha256` and `exported_at`. The hash covers the copied rows and each source text's hash, so exports of unchanged contents agree. A Source whose attributes hold `"redistributable": false` is published without its text, passages or context; the file's `withheld_sources` table keeps its text's hash and length, so a workspace holding the document can verify it, and citations into it stay: `cited_by` still finds the records that cite it. The returned `LayerExport` counts records, links, sources with text and withheld sources. Existing files are never overwritten.

External links and citations require `export_layer(path, version=..., base_layer="base")`, naming the attached published layer. The resulting dependent file includes a sealed reference manifest, not a copy of the base. Use `attach_layer(path)` or, for a change file, `apply_layer_changes(path, follows=...)` in a workspace with the matching base. The references are checked by stable ID, kind and identity fingerprint, including the text hash for documents. Only the exported rows are installed. Stated’s public readings already belong to the base. See [publishing a layer](cli.md#commands).

`attach_layer(path)` attaches a published file as a read-only layer, or brings an already attached layer to the file's version. It verifies the file holds exactly one sealed layer whose contents match its manifest hash, refuses a file whose layer name is the workspace's own or whose records exist in another layer, then applies the file in one transaction. Records and links are matched by ID: existing rows are updated in place, so record keys and therefore the workspace's links and citations survive versions; new rows are added; rows the new version lacks are deleted, except records the workspace still links to or cites, which stay and are reported. Source text is fixed: a version may add or withdraw a Source's text (withdrawal also removes its passages, context and indexed citations) but a different text for the same Source raises `ValueError` and nothing changes. The returned `LayerAttachment` counts records (`added`, `updated`, `removed`, `kept`) and links, and its `review` dict names `changed_linked_records`, attached records the workspace links to whose contents changed, `retired_linked_records`, those whose new contents carry status `superseded` or `retracted`, and `removed_upstream_but_linked`. Attaching the same version again is a no-op.

`apply_layer_changes(path, follows=VERSION)` brings an attached layer forward by a change file: a published layer file, written like any other, that holds only what is new or changed since the version it follows, plus any record its links need, such as a new document's company. It is how a layer too large to attach again, such as the base layer, takes in a day's documents. The file's manifest hash is verified and the layer must be at exactly the version named, so a file cannot be applied twice or out of order. Records the layer lacks are added with their text, passages and embeddings; a record it holds is rewritten only when its kind, text or attributes differ; a document's text is never replaced; nothing is removed. What the layer already holds is not read again, so the time taken follows the size of the change, not of the layer. The result has the same fields as `attach_layer`'s, and the layer's `content_sha256` becomes the hash of its previous hash and the change file's.

`pull_layer(address=None)` brings an attached layer to the latest version its publisher lists, by default the base layer's at `https://data.statedlabs.com/base/`. The publisher keeps a `versions.json` at the address: `{"layer": NAME, "versions": [...]}`, where each entry has a `version` and a `file` relative to the address, and a change file's entry also has the version it `follows` and the `sha256` of the file as served (gzipped when its name ends in `.gz`). From the version the workspace holds, each change file is downloaded, checked against that hash and applied with `apply_layer_changes`, one after the next. It returns a `LayerPull` with `layer`, the version held before (`was`) and now (`version`), and `applied`, one `LayerAttachment` for each change file. A failure stops there, and the change files already applied stay applied.

One table stores current records and another stores current links. Writes are atomic, and the last committed update wins. There are no revision counters, stale-edit checks or historical reads; a [cutoff](#point-in-time-reads) filters current rows by date. Schema format numbers only identify file layouts. During early development, incompatible formats raise `ValueError`; create a new database to use the current schema. No migrations are provided. Use one store per thread on a local filesystem; the API and schema are experimental.

## Connect existing records

```python
with RecordStore("research.sqlite", as_of="2024-06-28") as db:
    finding = db.create("Finding", text="Ramp requires utility approval", author_id="alice")
    company = db.create("Entity", text="Supplier A", author_id="alice")
    link = db.create_link(finding.id, company.id, "about", author_id="alice")
    incoming = db.connections(company.id, direction="in", relation="about")
    assert incoming.links == (link,) and not incoming.has_more
    assert incoming.records[finding.id] == finding
```

`resolve_id(value, link=False)` returns the full record (or link) ID for an exact ID or a unique prefix of at least 8 characters. It raises `KeyError` when nothing matches and `ValueError` when a prefix matches more than one. Operations that take record or Source IDs, including link ends and citation `source_id`s, accept the same prefixes and store full IDs. Links also carry `created_by`. `read_link(id)` returns current contents. `update_link` replaces its endpoints, relation and explanation in place, records the last editor and refreshes `updated_at`. `patch_link(id, author_id=..., from_id=None, to_id=None, relation=None, explanation=None)` changes only the fields given, in one transaction, and keeps the rest. Links always refer to current records. Agents reassess support when underlying understanding changes; the database does not preserve earlier assumptions or automatically determine whether a relationship is still valid.

`connections` returns links touching a record in creation order, with an optional exact relation filter. `direction` is `"both"` by default, or `"out"` or `"in"`; links keep their stored direction, so check `from_id` and `to_id`. `records` maps the ID at the other end of each returned link to that record's current contents, in first-seen order; a self-link maps the record to itself. The default limit is 100 links, the maximum is 1,000, and `has_more` reports omitted links in the chosen direction. Missing IDs raise `KeyError`; custom relation labels are allowed. Link deletion is not implemented.

One link connects two records with a given relation. `create_link`, `contribute`, `update_link` and `patch_link` raise `ValueError` naming the existing link when a write would add or produce a second link with the same `from_id`, `to_id` and `relation`; patch the existing link instead. Links in the opposite direction or with another relation are distinct.

`expand(seed_ids, depth=1, direction="both", relations=None, limit=100, per_record_limit=50)` walks current links breadth-first from up to 100 seed records, one or two hops, and returns an `Expansion`:
- `reached` lists each record once as a `Reached(record, depth, path)`, where `path` is the chain of links from a seed. Seeds come first at depth 0, then records in the order reached, each at its shortest depth with the first path found.
- `relations` restricts every hop to the named relations. `direction` applies at every hop.
- From any one record, at most `per_record_limit` links to records not yet reached are followed; records with more appear in `capped`, so hubs such as a layer Entity cannot flood the walk.
- `has_more` reports that `limit` (records beyond the seeds, 1–1,000) stopped the walk.

The walk reads one consistent snapshot. Unbounded recursion and path finding are not provided.

`relation_usage()` returns a `RelationUsage` for each combination of relation, source record kind and target record kind among current links, with its link count, ordered by relation, then by count. Agents use it to reuse the relation names a workspace already has. The database does not restrict relation labels; the [research skill](../stated/skills/stated-research/SKILL.md#relations) defines the standard vocabulary.

`relationships(entity_id, kind=None, limit=200)` returns the `Relationship`s standing for an Entity as of the cutoff, from both ends: those it is the subject of and those linked `with` it. A relationship is a Variable whose `set` attribute names a feature definition, with a `kind`, a `key` made of the kind and its other end, and a number or null as its `value`; the latest version of each key stands unless it is `retired`. The store refuses a second standing relationship of one key about a subject, and a `with` link from anything else. The [map design](map.md) gives the whole convention.

A feature whose value is a set keeps one value about a subject, the set's head. A `number` definition with `categories` is a set over a closed list: each member is a relationship with `member`, one of the categories, and a value of the definition's type, and the head is their sum within 0.005. A `count` that has members equals how many stand. The store checks both when a head is written or patched. `member_table(feature, entity_id=None, start=None, end=None)` returns a `FeatureTable` of every version of every member, by subject, member and date.

## List records

```python
with RecordStore("research.sqlite") as db:
    page = db.list_records(kind="Finding", author_id="alice", limit=100)
    while page.has_more:
        page = db.list_records(kind="Finding", author_id="alice", after=page.records[-1].id)
```

`list_records` returns a `RecordPage` of current records in creation order, optionally filtered by exact `kind`, `author_id` (the last editor), `created_by`, `since` (a UTC ISO date or time; keeps records created or edited then or later) and `where`, a dict of top-level attribute values that must all match. `where` values are strings, finite numbers, booleans or `None`, and match only the same JSON type: `1`, `1.0`, `True` and `"1"` are distinct, and `None` matches an explicit null, not a missing key. Pass the last returned ID as `after` to continue; `has_more` reports whether more matching records follow. The default limit is 100 and the maximum is 1,000. Invalid kinds, limits or author types raise `ValueError` (the retired `Question` kind, which layers published before its retirement may still hold, can be listed but not written), and an unknown `after` ID raises `KeyError`. Records created after a page is read appear on later pages.

`list_links(relation=None, author_id=None, created_by=None, since=None, after=None, limit=100)` pages through current links the same way and returns a `LinkPage` of `links` and `has_more`. `since` keeps links created or edited at or after the given UTC time, so an agent can see the connections others have added to the graph; `after` takes a link ID or unique prefix.

`sources_about(record_id, since=None, limit=20, offset=0, forms=(), items=())` returns a `RecordPage` of the Sources linked `about` a record, newest publication first and undated ones last. `since`, a date, keeps those published after it. At a cutoff it returns only what was published by then. Supply `forms` or `items` to select a document matching any listed form or item. The query skips `offset` matches before applying `limit`. Feature runs use the same filters when deciding whether to read and which documents to list.

## Check a model's formulas

A Variable with `role: output` may carry a `formula` attribute computing its `value` from the `key`s of Variables in the same Model (connected to it by `in_model`). Several Variables of a Model may share a `key` when they are versions of one quantity written as of different dates; the model operations read the latest version the store sees, by `as_of` and then creation, and leave out a key whose latest version is retired, so a store opened at a cutoff reads the model as it stood then: its inputs, its drivers and its formulas. That is how a dynamic model is kept. A session at each cutoff adds a driver as a new Variable linked `in_model`, changes an input or a formula with `patch` (a new version), drops a driver by patching it `retired: true` (a new version too), and runs `fill_model`; every earlier date still reads the model it had. `evaluate(formula, values)` evaluates one formula over a dict of key → value; `RecordStore.check_model(id, tolerance=1e-4)` evaluates every formula from stored values and returns a `ModelCheck`. The ID names a Model (checked over the latest version of each of its Variables), an Entity (the latest version of each feature about it, a Variable linked `about` the Entity, computed from one another) or one feature Variable (its formula against the versions it `depends_on`, taken as given values). It returns `inputs` and `outputs` counts, `checked` as `VariableCheck(key, stored, computed, matches, exact, problems)` per output with a formula, and `without_formula` keys: `matches` is within the tolerance and `exact` is equal number for number, false when the stored value is rounded. Each formula is checked on its own against stored values, so one wrong output does not fail its dependents, and a formula reads only the Variables it names, so a null value elsewhere in the model stops nothing. A Variable whose `value` is null is unknown: a formula that reads it yields null, which matches a stored null. A formula must name only Variables of the model that the output also links `depends_on`; naming others, its own Variable, an unknown key, or failing to evaluate is reported in `problems` rather than raised. Two Variables sharing a key, a non-Model ID, or a tolerance outside `[0, 1)` raise `ValueError`.

The language: numbers, keys, `+ - * / **`, unary minus, comparisons (chained allowed), `a if cond else b`, and the functions `min`, `max`, `sum`, `abs`, `prev`, `next`, `at` and `fill`. A value is a number or a row: a list labelled by the Variable's `periods`. A row keeps its own periods through `prev`, `next`, `at` and single-row aggregates; when rows combine, each is read at the output's periods, with `null` where a label is missing, or at identical labels when the output has none. Unlabelled lists combine by position and must have equal lengths. Scalars broadcast, and a `null` operand yields `null`. `min`, `max` and `sum` of one row aggregate across its periods, ignoring `null`; with several arguments they apply per period. `prev(x)` shifts a row one period later with `null` first and `prev(x, start)` fills that first period; `next(x[, end])` shifts the other way. `at(x, "2027")` returns one period's value from the row, and `fill(x, v)` replaces `null` by `v` over the output's periods. A formula may name its own Variable, only inside `prev(...)`, to define a recurrence; `evaluate(..., self_key=key, target=periods)` then computes it one period at a time. Anything else, including attribute access, indexing, other strings, booleans and other calls, is refused by `parse` with `ValueError`. `evaluate` takes `periods` (key → labels), `target` (the output's labels) and `self_key` as keyword arguments; `check_model` supplies them from the Variables.

`RecordStore.fill_model(id, author_id=...)` computes the formulas with results flowing through, each reading the computed values of the Variables it names, and stores each whose stored value is not exactly its result, in dependency order, returned in `ModelFill.written` as `FilledVariable(key, stored, value, id)`. The ID names a Model, an Entity (every feature about it, each computed from the latest version of its inputs) or one feature Variable. A Variable with no value yet that the store may edit is filled in place and linked `depends_on` the input versions used. Any other gets a new version: a Variable with the same text and attributes and the new value, carrying its `in_model` or `about` link, linked `updates` the old version and `depends_on` the input versions used; `id` is that new Variable, and the old value stays true of its own date. A formula that cannot be evaluated, or formulas that depend on each other in a cycle, raise `ValueError` before anything is written.

`RecordStore.state_rows(entity_id=None, features=None, start=None, end=None, limit=1000)` exports feature values as change points. A feature value is a Variable linked `about` an Entity whose `feature` attribute names a feature definition; its versions are that definition's values about that Entity, ordered by `as_of`, and Variables that only share the key are not read. For each Entity with any, it returns a `StateRow` at `start` holding the latest version of every feature stamped by then, and one at each later date up to `end` on which some feature changed, each with `entity_id`, `entity`, `date`, `values` (key → value), `periods` (labels of the keys holding rows) and `stamps` (key → the `as_of` of the version in use). Between rows the state is unchanged, so a daily series is a forward fill of these rows. `end` defaults to the store's cutoff, or today, and `start` to `end`, so with neither there is one row per Entity, its current state; `end` may not pass the cutoff; `features` names definitions by key (the key's current definition) or ID, one per key, by default every current one.

`RecordStore.feature_values(feature, entity_id=None, start=None, end=None, limit=1000, after=None)` exports every value of one feature definition with its evidence, one row per value, as a `ValuePage` of `values` and `has_more`. Each value is a dict with the subject, date, value, units, period, text, the value it `updates`, and `evidence`: each passage quoted by a Finding it depends on, directly or through an inference, with its byte range and the cited Source's attributes. Pass the last value's `id` as `after` for the next page.

`RecordStore.feature_table(features=None, subject_ids=None, start=..., end=None, every="day")` returns the daily feature table, a `FeatureTable(columns, rows)`: one row per subject and date, every `"day"` or `"weekday"` from `start` to `end` (default: the cutoff, or today), holding `subject_id`, `subject`, `date` and, for each feature in key order, its latest value dated on or before the date, `KEY_as_of`, the date that value is dated (when the feature last changed), `KEY_checked` (the date it was last read or confirmed) and `KEY_available` (the latest supporting source time as an ISO 8601 UTC string ending in `Z`, or `None` when unknown). All four are `None` before the first value. A value dated a day rests on what was published by the end of that day, so a model trading on it should act after that day. `subject_ids` defaults to every Entity with a value of the features.

## Check an answer document

`check_answer(db, answer)` checks the structured answer a session returns for a question and gives an `AnswerCheck` of `ok`, `problems` and `answer`. It only reads, so `db` can be a store opened with `read_only=True`; opened at a cutoff, the store hides what that date could not see and an answer citing it does not pass. The document is a dict with `title` (one line, at most 120 characters), `body`, and optional `sources` and `blocks`; the [answer skill](../stated/skills/stated-answer/SKILL.md) describes it for agents. `[n]` in the body or a text block cites `sources[n - 1]`. A source names a `record`. A document (a Source) is cited by its own words: its `quote` is required and must be exact text of the stored document. Any other record may carry a `quote`, which must be text of the record or of a passage it cites. Blocks are `text`, `quote` (shows a source's quote), `chart` (rows of labelled parts with a `unit`, and optionally `whole`, `rest_label`, `caption` and `lead`) and `flow` (a `from` node, proportional `parts` as in a chart with optional `note`s, and an optional `to` node with `items`); at most six blocks and one lead.

Every part a chart or flow draws names where its figure comes from. A Variable supplies its stored value (with `period` when the value is a row). A document supplies a `quote`, exact text of it, that holds the figure `as_written`; any other record holds `as_written` in its text or in a passage it cites. `as_written` times an optional `scale` must equal `value` to within 0.5%. A number worked out in the session is held nowhere and cannot be drawn.

Nothing is raised for a bad document: unknown keys at any level, missing, hidden or retired (`superseded`, `retracted`) records, uncited sources, misplaced `[n]` markers, quotes or figures that are not in the record or document, and parts that exceed `whole` are all listed in `problems`, and `answer` is `None`. When `ok`, `answer` is the document with full record IDs, each source's `kind`, and each part reduced to `label`, `record` and `value`.

## Define a feature

A feature definition holds the instructions an agent follows to produce one feature's value for a subject as of a date, and the type of that value. Definitions are procedures, not knowledge, so they are kept in their own table rather than as records: they never appear in search, and every cutoff reads them alike.

```python
with RecordStore("research.sqlite") as db:
    funding = db.define_feature(author_id="researcher", key="flighty_funding", type="number", min=0, max=1,
        instructions="How much of the subject's funding could leave within weeks, from 0 (none) to 1 (all), "
                     "judged from what it discloses about its depositors.")
```

`define_feature` takes the `key` every value carries, the `instructions`, and the `type`: `"number"` (optionally within `min` and `max`), `"count"` (a whole number, 0 or more, optionally bounded), `"boolean"`, `"category"` with its `categories`, or `"date"`, a day written `YYYY-MM-DD`; `units` is optional, and a derived feature gives the `formula` its values compute from other features' keys, which must parse (that the keys are other features is not checked). It returns a `FeatureDefinition` with those fields, its `id`, `author_id`, `written_at` (the UTC time the instructions were last written), `replaces` and `replaced_by`, and `values`, the number of Variables that name it. `read_feature(id_or_key)` reads one by ID, by a unique prefix of 8+ characters, or by key for the key's current definition; `list_features(replaced=False)` lists the current definitions by key. Definitions are written without a cutoff, since their instructions are fixed in the present and followed at every date.

A value is a Variable whose `feature` attribute is the definition's full ID, carrying its `key` (and `formula`, for a derived feature), usually linked `about` its subject, an Entity such as a company or a market. Its `value` must be null, a value of the type, or a list of them over `periods`; a create, edit, new version or `fill_model` result outside that raises `ValueError`, as does changing or removing a Variable's `feature`. Nothing checks a value beyond its type: it is the agent's reading under the instructions, linked to what it was read from.

`update_feature(id, ...)` rewrites a definition's instructions and type until a value names it. After that it is fixed, so every value stays tied to the instructions it was made under: define new instructions for the key with `replaces` naming its current definition, which then becomes the key's current definition. A key has one current definition; defining it again without `replaces` raises `ValueError`. Definitions are not yet carried with a published layer.

`schedule_feature(feature, every=..., start=...)` sets the dates a value is due for each subject: every `"day"`, `"weekday"`, `"week"`, `"month"` or `"quarter"` from `start`, a monthly or quarterly schedule keeping the start's day of the month or the month's last day; `every=None` clears it. A schedule is not part of the instructions and can change after values exist; new instructions defined with `replaces` keep the schedule of the definition they replace, unless they give a `formula`; a derived feature has none, since it is computed whenever its inputs change. `pending_work(feature, subject_ids, start=None, end=None, limit=1000)` returns a `PendingWork` with the scheduled dates from `start` (default: the schedule's start) to `end` (default: the store's cutoff, or today) on which a subject has neither a value of the definition dated that day nor a check: `total`, and `tasks`, each a `Task(subject_id, subject, date)`, subject by subject in date order, up to `limit`. A store at a cutoff sees the values and checks dated by then.

When a session finds nothing has changed, `confirm_value(value_id, author_id=..., expires=None)` records a check: the value, which must be the latest of its definition about its one subject and dated before the store's date, still holds on that date. The date is done without a repeated value, so a value's own date still says when it last changed, and `state_rows` is unchanged. `expires`, a date after the store's date, says when the reading would no longer hold with no new document, as when the instructions discount evidence past a certain age; a value carries it as its `expires` attribute, likewise after its own date. `run_features` gives a reading a session on its expiry date even if nothing new was published. It returns a `FeatureCheck(value_id, feature_id, subject_id, as_of, author_id, written_at, expires)`; a second check of the same value on the same date raises `ValueError`.

To inspect what runs have produced, `feature_coverage()` returns a `Coverage(definition, subjects, latest)` for each current definition: how many Entities have a value of it and the date of its latest value. `feature_subjects(feature)` returns a `FeatureSubjects` for a definition named by key or ID: the `definition`, the `earlier` definitions of its key it replaced (latest first), and `subjects`, each a `SubjectState(subject_id, subject, value_id, value, as_of, checked, values)` holding the latest value, the date it was dated (when the feature last changed), the latest date it was read by a value or a check, and how many values of the definition are about the subject; `in_sample`, the number of values dated on or before the day the instructions were written, which may carry hindsight; and `due`, the scheduled dates `pending_work` lists for those subjects, or `None` without a schedule or subjects. `feature_series(feature, subject_id)` returns a `FeatureSeries(definition, subject_id, subject, points, checks)`: every value about the subject in date order, each a `SeriesPoint(id, as_of, value, author_id, in_sample)`, and the dates checks found the latest value still held. A store at a cutoff sees the values and checks dated by then.

A value carries its definition's `key`; a derived feature's value also carries its `formula`, while a value of a feature without one may carry a formula of its own when it is a dynamic model's output, computed in its Model. About the Entity, `check_model` and `fill_model` take such an output as a given value. A derived feature, a definition with a `formula`, is never written by an agent. `stated.feature_runs.derive_features(db_path, subject_ids, author_id=..., start=None, end=None)` computes each subject's derived features at every date in the range on which a value of a feature they read is dated, in date order, each from the latest value of each input about the subject as of that date, a derived feature after the derived features it reads; a loop among them raises `ValueError`. Where the result differs from the latest value, or there is none, it writes a new value dated that day, carrying the formula, the inputs' shared `period` and the definition's `units`, linked `about` the subject, `depends_on` the inputs and `updates` the previous value. It returns `DerivedAt(subject_id, date, key, value, id, problem)` for each value written and each date nothing could be: an input without a value yet, inputs for different periods, an input that is a list over periods, or a result outside the type. Computing again after more inputs are written brings the derived values in line, since a date's newer version is its latest. `stated.features.derive(store, subject_id, author_id=...)` does the same for one date, the store's.

## Merge duplicates

`merge(keep_id, duplicate_id, author_id=...)` folds a duplicate record into the one kept and returns a `Merge` with the links `moved` and `dropped` (ones the kept record already had, and ones this store may not edit: a link written at another cutoff, or, without a cutoff, any link to a Finding, Model or Variable): the duplicate must be in the writable layer, of the kept record's kind, not a Source, and editable from this store, which is checked before anything moves; the kept record's `aliases` gain the duplicate's name and aliases when it is editable from this store too; a `supersedes` link is added and the duplicate's `status` becomes `superseded`. Each step is its own transaction.

## Fetch a page

`stated.fetch.fetch_page(url, contact=None)` downloads an HTML or plain-text page or a PDF and returns a `Page` with its final `url`, its `text` (`html_text(html)` for HTML, `pdf_text(data)` for a PDF, which needs `pypdf`) and `retrieved_at`; it raises `ValueError` for other content types, failed requests, SEC.gov addresses without a contact, and when `STATED_FETCH` is `0`. `contact(db_path)` reads `STATED_CONTACT` or `contact.txt` beside the database.

## Run the user's own agent

`stated.harness` runs the sessions of a feature run through the user's own coding agent. `ClaudeCode(executable="claude")` has `run(prompt, cwd=..., env=None, timeout=None, writable=())`, which starts Claude Code headless (`-p --output-format stream-json`) and returns the agent's final message. It adds `--allowedTools "Bash(stated:*)" Read Write`, the least the product needs, on top of the user's own settings. `Codex(executable="codex", model=None, reasoning_effort=None)` runs `codex exec --json --skip-git-repo-check -s workspace-write`, with `--add-dir` for each folder in `writable`, and returns the final message from its `-o` file. In exec mode Codex asks no one, so a command its sandbox refuses simply fails. A harness that cannot start, ends without a result, reports an error or runs past `timeout` raises `HarnessError`. When the subscription's limit is reached it raises `UsageLimit`, a `HarnessError` with `resets_at`: a Unix time or `None`, read from a `|<unix time>` suffix or a `resets 3:10pm (America/Denver)` clause. `install_skills(harness)` copies the bundled skills into the harness's `skills_directories()`, replacing older copies and removing retired ones. Any object with a `name`, `skills_directories()` and the same `run` works as a harness.

## Ask a question

`stated.ui.threads` holds what a read-only Ask needs apart from the page that asks. `ThreadStore(path)` keeps questions and their answers in its own SQLite file, apart from the graph, which no run reads: `create_thread(question, harness=name)`, `threads()` (newest first), `thread(thread_id)` (with its turns, each with its `question`, `as_of`, `effort`, `status`, checked `answer` or `error`), `start_turn(thread_id, question, effort=5, as_of=None)` and `finish_turn(turn_id, answer=... | error=...)`. `effort` is 1 or 5 minutes, `as_of` a date or `None`, and a thread takes one question at a time. `fail_interrupted()` marks turns still running as failed, for when the app starts. A file with another version is refused.

`run_turn(store, turn_id, db_path=..., harness=...)` answers a started turn with one fresh session of the harness and stores the result. The session gets `STATED_READ_ONLY=1`, so every command that writes is refused, `STATED_FETCH=0`, and `STATED_AS_OF` when the question carries a cutoff, so it sees what a feature session at that date sees. Its prompt names the [answer skill](../stated/skills/stated-answer/SKILL.md) and, for a follow-up, includes only successfully answered turns from that thread with the same cutoff. Unrestricted questions share context only with other unrestricted turns. The reply is checked again with `check_answer` by a store opened read-only at the same cutoff: a reply that is not an answer document or does not pass fails the turn with the reasons, as does a `HarnessError`. It is one session and nothing is retried. The session is stopped after twice its effort, and never less than five minutes over.

The read-only rule rests on the environment the session is started with, as a feature session's cutoff does: under it the command line refuses every command that writes and opens the database so that nothing can write to it.

## The app

`stated ui` opens a read-only feature viewer. Open `business_mix` to search by company or business line. The company list shows the revenue split at each company’s latest reading. Click a company to inspect its sources. **Feature definition** holds the full instructions and their date.

`stated.ui.server.make_server(db_path, harness=None, port=0)` builds the same `ThreadingHTTPServer` for tests; every read of the graph it makes is through a store opened read-only. `GET /api/status` gives the workspace folder and its layers. `GET /api/features`, `GET /api/features/KEY` and `GET /api/features/KEY/subjects/ID` return `feature_coverage()`, `feature_subjects(KEY)` and `feature_series(KEY, ID)` as JSON, where KEY is a key or definition ID. The list adds `published` for definitions whose values all come from read-only layers. Empty definitions and features with local values appear under **Your features**. `GET /api/features/KEY/readings` returns values and confirmations grouped by company and cutoff. `GET /api/records/ID` returns a record with its citations and one hop of connections, each carrying `seen_from`, the date a cutoff first sees it, so a value's evidence can be checked against its date. The page itself is served under `/`.

The local server also provides an Ask API. `GET /api/threads` lists the threads, newest first, and `GET /api/threads/ID` gives one with its turns. `POST /api/threads` with a JSON object `{"question": ..., "effort": 1 | 5, "as_of": DATE | null}` starts a thread and `POST /api/threads/ID/turns` asks a follow-up; each returns the thread at once with the new turn `running`, and one read-only session of the harness answers it in the background (`run_turn`). Effort is 5 when omitted. A question is refused with 400 when it cannot be asked, when the thread's last question is still being answered, or when the server was built without a harness. A request whose `Origin` is another site's, or whose body is not sent as `application/json`, is refused, because a session spends the user's own subscription. `GET /api/status` also gives `ask`: the harness's name, the efforts, and `service`, the address a catalog layer's documents are read and searched through (which logs the questions searched), or `null`. Turns still running when the app starts are marked failed: a session does not outlive the app that started it.

## Search for a starting point

```python
with RecordStore("research.sqlite") as db:
    results = db.search_records("utility approval", kind="Finding", limit=10)
    for record in results:
        print(record.text, db.connections(record.id).links)
```

`search_records` returns a tuple of current `Record` objects, searching only their `text`. The query is plain text: punctuation separates words, any query word can match, and quotes or boolean words have no query-language meaning. Empty or punctuation-only queries return an empty tuple. FTS5 supplies case-insensitive token matching and [BM25 ranking](https://sqlite.org/fts5.html#the_bm25_function); ties use record creation order.

The optional `kind` filter applies before the result limit. The default limit is 10 and the maximum is 1,000; results have no pagination or truncation flag yet. Invalid kinds, limits or non-string queries raise `ValueError`. SQLite triggers keep the index synchronized in the same transaction as each record write, so updated text replaces earlier searchable text immediately after commit.

This uses schema format 24. Databases created by earlier implementations must be recreated; no migration is performed.

## Ingest source text

```python
with RecordStore("research.sqlite") as db:
    source = db.ingest_source(
        description="Supplier A — Q2 filing",
        document_text="Utility approval is required before construction.",
        author_id="alice",
        attributes={"origin": "supplier-a-q2.txt", "published": "2024-05-07"},
    )
    assert source.kind == "Source"
    assert db.read_source_text(source.id, start_byte=0, end_byte=7) == "Utility"
```

`ingest_source` accepts already extracted text and returns a new Source record. Its `text` is the short description searched by `search_records`; the document body stays in a separate `source_content` table. The Source, its search entry and its UTF-8 body commit together. Text identical to an existing Source's raises `ValueError` naming that Source, unless `allow_duplicate=True`, which creates a new Source identity. Caller-supplied provenance belongs in `attributes`.

The body and its SHA-256 are stored in SQLite for this first ingestion slice. Text is preserved exactly, including whitespace, line endings and Unicode normalization. `read_source_text(id)` returns the full text; optional offsets select a half-open UTF-8 byte range `[start_byte, end_byte)`, fetching only that range. Invalid ranges or offsets inside a character raise `ValueError`. Missing IDs and records without ingested text raise `KeyError`.

`locate_source_text(id, quote, limit=10)` finds exact, nonoverlapping occurrences of a quotation and returns them in source order as `SourceSegment` objects with byte ranges suitable for citations and no document context. Matching compares UTF-8 bytes without whitespace, quotation-mark or Unicode normalization; no match returns an empty tuple. Blank quotes and limits outside 1–1,000 raise `ValueError`. The search reads the whole document into memory.

Source descriptions and metadata remain editable. Captured text stays fixed so future citation offsets keep their meaning; ingest a separate Source for different text. This is evidence identity, not record edit history. Parsing, original-file storage and section context will be added in later increments. Ingestion currently holds one document's text in memory and makes no model calls.

## Cite evidence

```python
with RecordStore("research.sqlite", as_of="2024-06-28") as db:
    finding = db.create(
        "Finding", text="Utility approval gates construction.", author_id="alice",
        attributes={"basis": "disclosed"},
        citations=[{"source_id": source.id, "quote": "Utility approval is required"}],
    )
    assert finding.attributes["citations"] == [{"source_id": source.id, "start_byte": 0,
                                                "end_byte": 28, "quote": "Utility approval is required"}]
    assert db.connections(finding.id, relation="supported_by").links[0].to_id == source.id
```

`create` and `update` accept optional `citations`: an iterable of objects with a `source_id` and either an exact `quote` or a `start_byte`/`end_byte` range. A quote must occur exactly once, compared as with `locate_source_text`; add `start_byte` (or `end_byte`) to choose among repeated occurrences, and the error lists their offsets. Errors name the failing citation (`citations[1]: ...`, prefixed in `contribute` with the record's index and ref). When no exact match exists but the source holds the quote with different whitespace, dashes or quotation marks, the error shows that exact text and its `start_byte`. A range without a quote is read from the source and must contain non-whitespace text. Citations are stored in order as `attributes["citations"]`, each with `source_id`, `start_byte`, `end_byte` and the exact `quote`.

The record write and one `supported_by` link to each distinct cited Source, authored by the writer, commit in one transaction. Invalid or ambiguous citations raise `ValueError` and missing sources `KeyError`, before anything is written. Supplying `citations` together with a `citations` attribute raises `ValueError`. On `update`, citations replace the attribute and add any missing `supported_by` links; existing links are kept, because link deletion is not implemented. Without the argument, `attributes` behave as before and nothing is validated or linked.

`cited_by(source_id, start_byte=0, end_byte=None, limit=100)` answers the reverse question: which records cite any part of a half-open byte range of a Source. It returns a `CitationPage` of `Citation` objects, each with the citing `record`, `source_id` and the cited `start_byte` and `end_byte`, in source order. One record appears once per overlapping citation. `has_more` reports truncation; the limit is 1–1,000. The whole document is the default range, and an `end_byte` past the text means its end. Other ranges outside the text raise `ValueError`, and IDs without ingested text raise `KeyError`.

The `citations` table behind it is derived from each record's `citations` attribute. Triggers rewrite it in the same transaction as every record write, including `update`, `patch` and attributes supplied directly. Entries that do not name an ingested Source and a valid integer range within its text are kept in the attribute but not indexed.

## Contribute several records at once

```python
with RecordStore("research.sqlite", as_of="2024-06-28") as db:
    result = db.contribute(
        author_id="alice",
        records=[
            {"ref": "f1", "kind": "Finding", "text": "Construction waits on utility approval.",
             "attributes": {"basis": "disclosed"},
             "citations": [{"source_id": source.id, "quote": "Utility approval is required"}]},
            {"ref": "f2", "kind": "Finding", "text": "Construction cannot start until {ref:f1} is resolved.",
             "attributes": {"basis": "inference"}},
        ],
        links=[{"from_id": "f1", "to_id": company.id, "relation": "about"},
               {"from_id": "f2", "to_id": "f1", "relation": "depends_on"}],
    )
    finding = result.records["f1"]
```

`contribute` creates records and links in **one transaction** and returns a `Contribution` with `records`, a dict from each caller-chosen `ref` to its new `Record`, and `links`, the created links in input order. Records take `ref`, `kind`, `text` and optional `attributes` and `citations`, with the same meaning as in `create`. Links take `from_id`, `to_id`, `relation` and optional `explanation`; either end can name a new record by its `ref` or an existing record by ID. Record `text` and link `explanation` can name a new record as `{ref:NAME}`, which is replaced by its full ID; IDs are assigned before anything is written, so any record in the call can be named, including the record itself. A placeholder that names no record in the call raises `ValueError`, and attributes and citations are stored verbatim. `create`, `update`, `patch`, `create_link`, `update_link` and `patch_link` raise `ValueError` for `{ref:...}` text, since they have no refs to resolve. One `author_id` applies to everything written. The `supported_by` links created for citations are not repeated in `links`.

Any invalid item, missing endpoint, failed citation or constraint violation rolls back the whole contribution, so a failed call can be retried without leaving partial writes. A call that committed but whose result was lost is not deduplicated; check the graph before retrying. Refs must be unique nonblank strings that are not existing record IDs; unknown keys and batches over 1,000 records or 1,000 links raise `ValueError`.

## Split a source into passages

```python
with RecordStore("research.sqlite") as db:
    count = db.chunk_source(source.id, max_chars=2000)
    for passage in db.read_passages(source.id, limit=100):
        text = db.read_source_text(passage.source_id,
                                   start_byte=passage.start_byte, end_byte=passage.end_byte)
        print(passage.ordinal, text)
```

The dependency-free splitter caps each passage at `max_chars` Unicode characters (default 2,000), with zero overlap. Before a cut, it prefers the last paragraph break in the latter half of the window, then a line break, then whitespace; otherwise it cuts at the character limit. The final remainder stays intact. Whitespace and original text are preserved exactly. This is a character budget, not a token budget, and the splitter does not detect semantic sections or understand tables.

`chunk_source` replaces the current passage set atomically and returns its count. It processes one document in memory. `read_passages` returns `Passage` locators containing `source_id`, zero-based `ordinal`, `start_byte` and `end_byte`, in source order. Its default limit is 100 and maximum is 1,000; use `start_ordinal=last.ordinal + 1` to continue. These reads use the current set, so concurrent rechunking can change later pages. An ingested but unchunked source returns an empty tuple; missing ingested text raises `KeyError`.

Alternative chunkers can call `set_passages(source_id, ranges)` with UTF-8 byte ranges covering the entire document, in order, without gaps, overlap or empty passages. Boundaries must fall between UTF-8 characters. The built-in `stated.chunking.split_ranges` is a pure function independent of SQLite. Passage rows store only locators; document text stays in `source_content`. Rechunking changes passage positions, so evidence references must use Source IDs and byte ranges rather than ordinals. Section context remains a later increment.

## Search document evidence

```python
with RecordStore("research.sqlite") as db:
    segments = db.search_documents("utility approval", source_ids=[source.id], limit=5)
    for segment in segments:
        print(segment.source_id, segment.start_byte, segment.end_byte, segment.text)
    assert segments[0].text == db.read_source_text(
        source.id, start_byte=segments[0].start_byte, end_byte=segments[0].end_byte,
    )
```

Call `chunk_source` or `set_passages` first: ingestion alone does not make the document body searchable. `search_documents` returns a tuple of `SourceSegment` objects, each with a Source ID, half-open UTF-8 byte range, exact original text and optional `document_context`. Each search result covers one matching passage; the separate RSE selector can combine supplied adjacent passages into longer ranges with the same locator contract. Read the Source record separately for its description and metadata.

Query words follow the same plain-text rules as `search_records`. BM25 ranks separate header and body fields, with initial weights of 0.5 and 1.0 respectively; these are starting defaults, not tuned relevance guarantees. Ties use Source creation order, then passage ordinal. Source descriptions, attributes and research records are not included in this search. Omit `source_ids` to search all indexed documents, or supply an iterable of IDs to restrict matches before applying `limit`. An empty iterable matches nothing; duplicates have no effect. BM25 statistics still use the full passage corpus. Multiple results can come from one Source.

The default result limit is 10 and the maximum is 1,000. Invalid query, limit or filter types raise `ValueError`; filter IDs without ingested source text raise `KeyError`. Empty queries and scopes containing only unchunked documents return an empty tuple. Results have no pagination, truncation flag or total text budget yet.

SQLite triggers synchronize the passage index within the passage write transaction, including rollback on failure. The [contentless-delete FTS5 index](https://sqlite.org/fts5.html#contentless_delete_tables) stores search terms without another copy of the source text. Search selects locators and document context together, then reads those ranges from fixed canonical text; the ranges remain valid if another connection rechunks the document meanwhile. Reranking and RSE are optional subsequent steps; automatic connected research remains planned.

## Add document context

```python
with RecordStore("research.sqlite") as db:
    context = db.set_document_context(
        source.id,
        title="Supplier A — Q2 filing",
        summary="Filing excerpt describing utility approval required before construction.",
        author_id="research-agent",
        provenance={"method": "agent-authored"},
    )
    segment = db.search_documents("Supplier", source_ids=[source.id])[0]
    assert segment.document_context == context
    assert segment.text == db.read_source_text(source.id)
    print(context.header)
```

`set_document_context` stores a caller-supplied **document** title and summary once per ingested Source, separately from its record description and original text. It returns a `DocumentContext` with those fields, the Source ID, last editor, UTC `updated_at` and optional JSON provenance. Its `header` is the title, a newline and the summary. A title must be nonblank; an empty summary represents title-only context. This operation makes no model calls.

Context can be supplied before or after chunking. Writes replace current context and provenance in full; omitted provenance becomes `{}`. Triggers refresh every affected passage's search entry in the same transaction. Source text, citation ranges, passage boundaries and the Source record's timestamp stay unchanged. No earlier context is retained. Later chunks automatically use the current context.

### Generate document context with a model

```python
from stated import OpenRouterContextWriter, write_document_context

with RecordStore("research.sqlite") as db:
    context = write_document_context(db, source.id, writer=OpenRouterContextWriter(), author_id="research-agent")
```

`write_document_context(db, source_id, writer=..., author_id=...)` follows [dsRAG's AutoContext](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/auto_context.py). It asks for the document's title from its first ~3,000 words, then for a one-sentence summary of the form "This document is about: …" from its first ~6,000 words and the title. When the document is longer, each prompt says it holds only the start of the document. dsRAG truncates at 4,000 and 8,000 tokens; counting words avoids a tokenizer dependency. The prompts ask for a short answer and to treat the document as data, not instructions. The model calls finish before the context is stored with `set_document_context`, outside any transaction. The CLI's `ingest` calls it for every new Source when `OPENROUTER_API_KEY` is set; `ingest_source` itself makes no model calls. Provenance records `method: "model"`, the writer's model and reasoning effort, and whether the text was truncated. An empty title raises `ValueError`, and a failed call raises; neither writes anything.

`OpenRouterContextWriter(model="openai/gpt-6-luna", reasoning_effort="low", api_key=None, timeout=60)` calls OpenRouter's chat completions endpoint with `OPENROUTER_API_KEY`. `reasoning_effort=None` omits the reasoning setting. Subclass `ContextWriter` and implement `complete(prompt)` to use another provider; `describe()` supplies its provenance.

`read_document_context(source_id)` returns the current context, or `None` for an ingested Source without context. Missing IDs and records without ingested text raise `KeyError`. Non-string titles/summaries or invalid provenance raise `ValueError`; blank titles/authors violate SQL constraints and raise `sqlite3.IntegrityError`.

Search returns context as a separate field, captured with the matching index entries. A concurrent edit cannot replace it midway through a result. Header-only queries can match every passage in a document; the header provides document context and is not a quotation from the returned passage. Section summaries remain a future increment.

`embed_source(db, source_id, embedder=...)` embeds each of a Source's passages and stores the vectors, which a search inside named documents or about one record uses when there are more than 50 passages. `OpenAIEmbedder()` asks OpenAI with `OPENAI_API_KEY`; `OpenRouterEmbedder()` asks for the same model through OpenRouter with `OPENROUTER_API_KEY`. Both give the same vectors under the same model name, `text-embedding-3-small`, so either can search what the other embedded. For another provider, subclass `Embedder` and implement `_embed(texts)`; a graph holds vectors of one model.

## Rerank document evidence

```python
from stated import OpenRouterReranker, RecordStore

# Reads OPENROUTER_API_KEY from the environment; alternatively pass api_key=.
reranker = OpenRouterReranker(model="voyageai/rerank-2.5")
query = "What could delay construction?"
with RecordStore("research.sqlite") as db:
    candidates = db.search_documents(query, limit=50)

results = reranker.rerank(query, candidates)
for result in results:
    print(result.score, result.segment.source_id, result.segment.text)
```

Supported `model` values are `typesafe/jev-1.13`, `cohere/rerank-4-pro`, `cohere/rerank-5-fast` and `voyageai/rerank-2.5`. All four use your OpenRouter account. Set the environment variable in your calling process or supply the key explicitly; the library does not load `.env` files. Construction makes no requests; scoring sends the query, candidate text and document headers to the configured model.

`score(query, segments)` returns a tuple of raw 0–1 scores in input order. `rerank(query, segments)` returns every candidate as a `ScoredSegment(segment, score)`, sorted by descending score with stable ties. Both accept a sequence of `SourceSegment` objects. Text, document context and byte locators remain attached to the original objects. Empty candidates return `()` without requests; blank queries are rejected. Neither method filters low scores, truncates results, writes scores to SQLite or holds a database transaction across model calls.

Cohere and Voyage use one [native rerank request](https://openrouter.ai/docs/cookbook/evaluate-and-optimize/rag) per query, with separate document-context and passage fields encoded as JSON strings for Pro and Voyage. Fast receives the header and text separated by a blank line. Its score transform uses [filing calibration](examples/inventory/efficiency.md#comparing-reranker-scores) before the Cohere transform. Jev uses one [Decisions request](https://openrouter.ai/docs/guides/community/jev) per candidate, asking whether the passage supplies relevant evidence, including partial or contradictory evidence. Its rubric treats the document header as context, not evidence. Jev concurrency is bounded by `max_workers` (default 4); `timeout` defaults to 30 seconds **per request**, not for the entire reranking operation. Provider input limits apply; this implementation does not truncate or split oversized requests. Failed calls and incomplete or invalid scores raise errors; there are no automatic retries or fallback providers.

These scores share a numerical range, **not a calibrated probability scale**. Before RSE, `retrieve` applies the adapter's `transform(score)`: dsRAG's beta CDF for Cohere and Voyage, identity for Jev. Raw scores remain accessible. The adapter preserves the scoring inputs from our [Jev experiment](https://github.com/Implied-Capital/Stated/pull/11) and the plain-query configuration of our [Cohere/Voyage comparison](https://github.com/Implied-Capital/Stated/pull/12).

To use a direct provider, a local model or caller-supplied scores, subclass `Reranker` and implement `_score(query, segments)`. It receives a nonblank query and a nonempty tuple of segments and must return one finite 0–1 score per segment in input order. The base class supplies validation and sorting:

```python
from stated import Reranker

class MyReranker(Reranker):
    def _score(self, query, segments):
        return my_model.score(query, segments)  # Your implementation; same order.
```

For one filing, `stated.filing_search.FilingSearch.configured().ranges(db, doc, query)`
returns selected UTF-8 byte spans. Use the Source record from the same cutoff.
It searches within that document using its stored embeddings and a temporary
SQLite FTS5 index over its text, fuses the rankings and scores up to 64 chunks.
For catalog documents the base service receives the query and returns dense
hits. The client verifies their text against the filing. The title and section
headings are ranking context. Only source text is evidence. The RSE budget
is 16 chunks of up to 800 characters, split for citation at 2,000 characters.
Short documents within that budget go straight to the reader. Supply your own
providers with `FilingSearch(reranker=..., embedder=...)`.

This follows [dsRAG's abstract reranker interface](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/reranker.py), with raw scoring, score transformation and sorting kept explicit. Custom adapters inherit an identity `transform(score)` and can override it to return a finite relevance value in [0, 1]. No provider registry, serialization or database schema change is needed.

## Retrieve evidence

```python
import tiktoken  # Optional: pip install tiktoken; any token counter can be supplied.
from stated import OpenRouterReranker, RecordStore, retrieve

encoding = tiktoken.get_encoding("cl100k_base")
count_tokens = lambda text: len(encoding.encode(text, disallowed_special=()))
reranker = OpenRouterReranker(model="voyageai/rerank-2.5")
with RecordStore("research.sqlite") as db:
    result = retrieve(
        db, "What could delay construction?", reranker=reranker,
        count_tokens=count_tokens, candidate_limit=50,
        max_segment_tokens=2000, max_total_tokens=6000,
    )
for excerpt in result.excerpts:
    print(excerpt.segment.source_id, excerpt.segment.start_byte, excerpt.segment.end_byte)
    print(excerpt.token_count, excerpt.render())
print(result.transformed_scores)  # RSE relevance inputs, aligned with scored_passages.
```

`retrieve` chooses candidate passages, scores **only those candidates**, transforms their scores through the reranker adapter, and runs RSE. Optional `source_ids` or `about` constrain the search, and `stage_one` says how the candidates were chosen. Given an `embedder` of the model whose vectors the database holds, a search inside documents takes every passage when there are no more than the candidate limit and otherwise the nearest by embedding; a search of everything takes the nearest by embedding in a database of up to 25,000 embeddings where every passage has one (`RecordStore.nearest_passages` compares them exactly), and in a larger one through its index. Otherwise candidates are found by words (BM25), which covers only layers with a keyword index. The result exposes `excerpts`, `scored_passages` with raw scores in search order, and aligned `transformed_scores` used by RSE. Provider failures and incomplete candidate scores remain errors. The candidate limit bounds retrieval recall.

### The index over every embedding

`stated.vector_index.index_vectors(db_path)` builds the index a search of everything reads in a large database, and later adds the passages embedded since; `stated index-vectors` runs it. It follows [minDB](https://github.com/D-Star-AI/minDB): a compressed Faiss index (PCA to 256 numbers, clusters, product quantisation to 32 bytes a passage) gives a shortlist of 500 passages, and the store compares the shortlist's stored embeddings exactly. The index lives in a folder beside the database and holds nothing the database does not: delete it and build it again at any time. It keeps the day each passage's Source is first seen, so a search at a cutoff looks only among passages a reader on that date could see, and the store checks each passage it returns against the cutoff again. Passages embedded after the index was built are compared exactly with the shortlist until `index_vectors` adds them. `open_index(db_path)` gives the open index, or `None` when none was built; its `nearest(vector, as_of=DATE)` is the shortlist, as passage keys. Install Faiss and NumPy for the vector index with `pip install "stated-ai[index]"`. `fetch_index(db_path)` downloads the index published for the base layer instead of building one, when the base's list of versions names one, and then adds the passages embedded since; it is for a database started from the full base, whose passages are numbered as the index numbers them, and it refuses an index that does not fit.

As in dsRAG, an unreturned passage between hits receives the negative `irrelevant_chunk_penalty`. RSE can bridge it when the summed utility justifies the span. For example, hits at positions 10 and 13 can form one excerpt by paying two penalties for positions 11 and 12. Those intervening passages are never sent to the reranker.

The store reads intervening text for exact token accounting and excerpt assembly, only between hits close enough to fit `max_segment_passages`. No exterior neighbors are read. Gap locators are captured together before body reads and model calls; search-time document context is preserved. Rechunking that removes a hit's exact passage anchor before that capture raises `ValueError` asking the caller to repeat search. Captured byte ranges survive later rechunking. No database transaction spans a model call.

### Token budgets

Supply a deterministic `count_tokens(text)` for the model that will **consume** the excerpts; it need not be the reranker's tokenizer. There is no character-based estimate or required tokenizer dependency. The counter sees each complete rendered excerpt: document header, two separating newlines, then canonical text. `excerpt.render()` returns exactly that string, and `excerpt.token_count` records its cost. Each excerpt must fit `max_segment_tokens`; the sum of those counts must fit `max_total_tokens`. Repeated headers are charged each time. Reserve additional tokens for your own prompt, citation wrappers and separators between rendered excerpts.

The selector counts complete spans instead of adding per-passage counts, since tokenization can merge across boundaries. It also continues past an oversized prefix because appending text can reduce token counts. Counts are cached within an extraction call. Excerpts contain at most `max_segment_passages=32` passages, bounding interval work. Individual oversized passages are never cut, though a longer span can fit if its combined encoding is smaller. Empty input or insufficient evidence/budget returns no excerpts.

### Score transforms and selection

The OpenRouter adapter uses [dsRAG's score transformations](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/reranker.py):

| Adapter model | Transform before RSE |
| --- | --- |
| `cohere/rerank-4-pro` | `beta.cdf(score, 0.4, 0.4)` |
| `voyageai/rerank-2.5` | `beta.cdf(score, 0.5, 1.8)` |
| `typesafe/jev-1.13` | Identity: scores are unchanged. |

These monotone transformations reshape scores for RSE; they do not estimate benchmark-support probabilities. A small standard-library implementation evaluates the beta CDF using the [incomplete-beta continued fraction](https://dlmf.nist.gov/8.17.v); SciPy is only an optional test reference. dsRAG's adapters default to older Cohere v3 and Voyage rerank-2 models. We retain their parameters as a starting point for the newer models; they are inherited from dsRAG, not fitted to Stated's data.

The [dsRAG-derived selector](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/rse.py) gives each passage `exp(-rank / decay_rate) * score - irrelevant_chunk_penalty`, with zero-based relevance ranks and stable input-order ties. By default, it multiplies this utility by `max(1, passage_characters / 700)`; `chunk_length_adjustment=False` disables this dsRAG heuristic. This utility weighting is separate from token accounting. It greedily selects the best nonoverlapping intervals, allowing weak intervening material when nearby evidence outweighs its cost. Endpoints must have nonnegative utility. Equal values favor the first encountered Source, then the earliest start and end. `excerpt.value` is summed utility and can exceed 1; it is not a probability.

Both `retrieve` and `extract_segments` use [dsRAG's balanced scoring defaults](https://github.com/D-Star-AI/dsRAG/blob/5215e9791133fc1ad383af043fb2fde0e7d4e4d4/dsrag/rse.py#L152): `irrelevant_chunk_penalty=0.18`, `minimum_value=0.5`, `decay_rate=30` and `chunk_length_adjustment=True`. Pass explicit keyword overrides through `retrieve` to change selection. Score transforms never change these defaults. Stated retains its token budgets, 32-passage span limit and five-excerpt limit; these are adaptations, not dsRAG's chunk-count budgets.

### Use the selector directly

```python
from stated import extract_segments

scores = tuple(reranker.transform(score) for score in reranker.score(query, candidates))
excerpts = extract_segments(
    candidates, scores, count_tokens=count_tokens,
)
```

`extract_segments` remains a pure, single-query function accepting aligned `SourceSegment` passages and relevance scores. It performs no database reads or score transformations. Apply `reranker.transform` once before calling it directly, as above. Supply intervening passages with `None` scores to allow bridging; each receives only the negative penalty. `retrieve` supplies these automatically. The example above can combine only contiguous candidates because no intervening passages were supplied. Returned `ExtractedSegment` objects contain `segment`, `value` and `token_count`.

Passages from one Source must not overlap or repeat, and text must match declared UTF-8 byte lengths. Missing ranges and different context snapshots are hard boundaries; separate excerpts are never stitched into a purported continuous quotation. Multiple-query allocation and automatic connected-research retrieval remain planned.

## What the graph remembers

The store supports five record types:

| Record type | What it represents | Examples |
| --- | --- | --- |
| **Entity** | Something research refers to repeatedly, with a stable identity across investigations. | A company, product, facility, commodity or regulation. |
| **Source** | Material used as evidence, with enough provenance to identify the document and locate the relevant passage. | A filing, transcript, analyst note or interview record. |
| **Finding** | A statement or conclusion from an investigation, with its supporting evidence or reasoning. | A supply relationship, business mechanism, estimate or scenario assumption. |
| **Model** | A company's driver model: Variables for its inputs and outputs, with formulas, maintained at each cutoff. | A memory maker's revenue as bits shipped times price, per product line. |
| **Variable** | An identifiable input, intermediate value or output within a model, connected to its research basis. | A capacity assumption, utilization estimate or revenue forecast for a specified period. |

These are lightweight labels on a common record structure: a stable ID, a type, readable text and flexible metadata. Records connect through named links. Company and facility labels, sector-specific details and new relationship labels can develop through use. The initial vocabulary is extensible; separate tables or elaborate schemas for each type are not required.

**Findings are independently addressable.** A finding about a supply relationship connects to the supplier, customer and product, as well as its evidence. Other findings can depend on it, challenge it or revise it. Disclosed facts, agent interpretations and scenario assumptions remain distinguishable.

**Models connect numbers to evidence.** Each input Variable links to the Findings and Sources it rests on, and each output carries the formula Stated checks it against. Versions dated by cutoff let a model be read as it stood on any date, which is what a dynamic-model feature needs.

For example, in a hypothetical investigation:

- **Entities:** Supplier A, Customer B and Product P.
- **Source S1:** A filing disclosing their supply relationship, with a reference to the relevant passage.
- **Finding F1:** Supplier A supplies Product P to Customer B. It connects to those entities and is supported by S1.
- **Finding F2:** Customer B's project delay could affect Supplier A's revenue. This inference depends on F1 and the customer's ability to postpone deliveries.

A later agent that finds the contract terms can revisit F2. A source that challenges F1 can prompt a review of the findings that depend on it.

Records store current understanding, its last editor and a last-edited timestamp. Updates replace previous contents. Disagreements can remain explicit as separate Findings connected to one another. Later investigations build on the current graph.
