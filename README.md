# Stated

**Build point-in-time features in Python.** Extract values from SEC filings, import your own data and derive new features from both. Each row in the resulting pandas DataFrame uses only information available by its date.

For example, how much of each supplier’s annual revenue came from Apple? Here’s what you could have known at each quarter end, based on the latest 10-K.

| As of | Cirrus Logic | Skyworks Solutions |
| --- | ---: | ---: |
| March 31, 2025 | 87% | 69% |
| June 30, 2025 | 89% | 69% |
| September 30, 2025 | 89% | 69% |
| December 31, 2025 | 89% | 67% |

Cirrus Logic [filed in May](https://www.sec.gov/Archives/edgar/data/772406/000077240625000014/crus-20250329.htm), so its new figure first appears in June. Skyworks [filed in November](https://www.sec.gov/Archives/edgar/data/4127/000000412725000085/swks-20251003.htm), so its figure changes in December.

## Install

Use Python 3.12+ with SQLite 3.51.3+ and FTS5. If your Python ships an older SQLite, [use a uv-managed Python](CONTRIBUTING.md#develop-locally). Sign in to [Claude Code](https://code.claude.com) and set `OPENROUTER_API_KEY` in your environment for ranking passages.

```bash
python -m pip install "stated[features] @ git+https://github.com/Implied-Capital/Stated.git"
```

The first preview downloads the filing catalog (about 158 MB). Stated fetches filing text as needed and saves your work locally. The search service logs queries, OpenRouter ranks candidate passages, and Claude Haiku 5.5 reads the selected excerpts. [Preview and run can incur charges](docs/cli.md#read-one-filing).

Run `python -m stated.examples` for [three examples from real filings](docs/examples/README.md)
without credentials or downloads. To inspect a cited passage in the local viewer, run `stated demo`.

## Run your first feature

Start with the Apple example. The question specifies what to count, the unit, and when to return a missing value.

```python
from stated import Feature

apple = Feature(
    name="apple_share",
    question=(
        "What fraction of annual net sales came from Apple in the latest fiscal year? "
        "Include sales through intermediaries. Return null if the share is undisclosed."
    ),
    type=float,
    units="fraction of net sales",
    min=0, max=1,
    forms=("10-K",),
)

plan = dict(tickers=["SWKS", "CRUS"], start="2025-01-01", end="2025-12-31")
sample = apple.preview(tickers=plan["tickers"], as_of=plan["end"])
print(sample[["company", "apple_share", "explanation"]].to_string(index=False))
for citation in sample.evidence.iloc[0]:
    print(citation["url"], citation["quote"])
```

Check that the Skyworks passage includes indirect sales. You can edit the question and preview again without saving any values. Stated verifies each cited passage against its source. The model can still misinterpret it or draw on later knowledge.

### Estimate the work and build the table

```python
print(apple.estimate(**plan, sample=sample))
df = apple.run(**plan)
print(df.pivot(index="date", columns="company", values="apple_share"))
df.to_csv("apple_share.csv", index=False)
```

The preview made two model calls. The saved run produced eight rows from four more calls, one per new 10-K. The estimate uses filing dates and the reader cost reported by your preview. It excludes retrieval fees.

Run the same call again to resume after an interruption or reload a completed table. Use a new feature name when you change the question. Open the table locally to check coverage, sort by quarter, and click a value to see the filing passage behind it.

```python
apple.review()
```

Stop the local viewer with Ctrl+C. In a notebook, [use `block=False`](docs/python-api.md#review-saved-readings) to keep working.

## How fast did sales grow outside Apple?

Import each supplier’s annual sales in millions of dollars. The dates below
are when the companies published those figures in their 10-Ks.

```python
import pandas as pd

sales = pd.DataFrame([
    (772406, "FY2024", "2024-05-24T20:01:20Z", 1788.890),
    (772406, "FY2025", "2025-05-23T20:02:40Z", 1896.077),
    (4127,   "FY2024", "2024-11-15T21:37:43Z", 4178.0),
    (4127,   "FY2025", "2025-11-07T21:08:12Z", 4086.9),
], columns=["cik", "period", "available", "revenue"])

revenue = Feature.from_table("revenue", sales)
non_apple_sales = revenue * (1 - apple)
growth = non_apple_sales.yoy().compute("growth")
print(growth.dropna(subset=["growth"])[["company", "period", "growth"]])
```

Cirrus Logic’s total sales rose 6.0% in FY2025, but estimated sales outside
Apple fell 10.3%. Skyworks went the other way, down 2.2% overall and up 4.1%
outside Apple. The estimates inherit rounding in the reported shares.

Stated matches the fiscal year and CIK before doing the math. Until both
inputs arrive, growth stays missing. [Inspect the four inputs or compute
quarterly changes](docs/python-api.md#derive-features) without another model call.

You can also [separate pricing from volume](docs/python-api.md#what-drove-revenue-growth).
Chemours grew sales 7.1% in FY2022 even as volume contributed −5 percentage
points. Pricing added 19 points. Year-end inventory rose 27.8%.
When a company breaks growth down by business, [weight the segment results
by prior sales](docs/python-api.md#derive-growth-from-segment-disclosures).

## Which companies grew faster than their peers?

With the [published features](docs/features.md#read-a-published-release) in your
local catalog, compare each company’s growth with a benchmark weighted by its
own business mix. A company with 60% of sales in diagnostics and 40% in tools
gets a 60/40 blend of the two peer medians.

```python
from stated import mix_adjusted_growth

results = mix_adjusted_growth("2026-11-30")
print(results.query("status == 'ok'")[["company", "growth", "peer_growth", "excess_growth"]])
```

[Inspect the peers, coverage rules and underlying evidence](docs/python-api.md#compare-growth-by-business-mix).

## Bring your own returns

Pass a CSV path or pandas DataFrame with `date`, `cik` and `return`. Include every
trading date. Use decimal close-to-close total returns, so 1% is `0.01`.

```python
from stated import align_returns

panel = align_returns(df, "returns.csv")
print(panel[["date", "cik", "cutoff", "exposure", "return"]])
```

The first date establishes the starting close. Each subsequent return gets the
latest feature reading dated before its starting close. Your data stays local.
With a larger universe, [estimate daily factor returns](docs/factors.md#bring-your-own-returns)
directly from the same file.

## Build your own feature

- **Pick the measure.** Use `bool` for yes or no, `int` for counts, `float` for amounts or ratios, `str` with a list of categories, or `datetime.date` for dates. By default Stated reads the newest 10-K or 10-Q at each calendar quarter end.
- **Read multiple rows.** [Extract a table with citations for each cell](docs/python-api.md#extract-a-table-from-each-filing), then [measure geographic revenue exposure](docs/python-api.md#check-geographic-revenue-exposure) or write your own formula.
- **Pick the companies.** Tickers select a fixed group as of the end date. For a historical index, [pass a DataFrame of dates and SEC CIKs](docs/python-api.md#estimate-and-run-a-feature). The [catalog](docs/base-layer.md) covers companies that have been in the Russell 1000 since 2016. It does not include dated index membership.
- **Respect the cutoff.** Each row includes when the value changed, when it was last checked and when the evidence became public. A cutoff includes the entire UTC day, including after-close filings. Use the row after that day. See [lookahead risks](docs/features.md#lookahead-what-stated-handles-and-what-it-doesnt).

## Status

Stated is early software. The Python API supports previews, cost estimates and resumable runs over real filings. The database format can change without migrations. The [capability guide](docs/capabilities.md) covers the data, search, Ask, features, factors and risk model, with examples and limitations.

[Python API](docs/python-api.md) · [Feature design](docs/features.md) · [CLI](docs/cli.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License and foundations

[MIT](LICENSE). Retrieval adapts [dsRAG](https://github.com/D-Star-AI/dsRAG) and storage draws on [minDB](https://github.com/D-Star-AI/minDB). See [NOTICE](NOTICE) for attribution. The [filing compilation](https://statedlabs.com/data/) and [published features](https://statedlabs.com/features/) use CC BY 4.0. Source documents retain their own terms.
