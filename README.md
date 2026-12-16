# Stated

**Build point-in-time features from unstructured data in Python.** Ask the same question across companies and dates. Bring earnings calls, news or research notes, or start with SEC filings. Get a pandas DataFrame and trace each reading to the source.

For example, how wide was management’s full-year earnings guidance? Extract the low and high from a call, then divide the spread by the midpoint.

| Earnings call | Adjusted EPS guidance | Relative width |
| --- | ---: | ---: |
| General Motors · FY2023 | $6.00–$7.00 | 15.4% |
| Pfizer · FY2026 | $2.95–$3.05 | 3.3% |
| Accenture · FY2022 | Basis unspecified | Unknown |

[See the source links and calculation](docs/examples/transcripts.md). These are historical disclosures. The calls happened at different points in the companies’ fiscal years.

## Install

Use Python 3.12+ with SQLite 3.51.3+ and FTS5. If your Python ships an older SQLite, [use a uv-managed Python](CONTRIBUTING.md#develop-locally).

```bash
python -m pip install "stated[features] @ git+https://github.com/Implied-Capital/Stated.git"
stated examples transcripts
```

This imports excerpts from two Cisco earnings calls and computes guidance widths from eight other calls using numeric summaries. No sign-in, catalog download or model calls. Run `stated examples` for more calculations or `stated demo` to inspect a disclosure in the browser.

## Bring your own text

```python
from stated import Documents, Feature
from stated.examples import transcripts

calls = Documents("earnings call", db="cisco-calls.sqlite")
calls.add(transcripts())  # Replace with a DataFrame or "calls.csv"
print(calls.search("orders", as_of="2025-03-31")[["title", "text"]])

orders = Feature("order_growth", "What year-over-year change in product orders did management "
                 "report? Return 5 for 5% growth, or null if missing.",
                 float, units="percent", documents=calls)
plan = dict(subjects=["Cisco"], start="2025-01-01", end="2025-06-30")
print(orders.estimate(**plan))
```

Use one row per document with `subject`, `available` and `text`. You can also supply a `cik` instead of a subject ID, or a `path` instead of text. March sees only [Cisco’s February call](https://s21.q4cdn.com/812015656/files/doc_financials/2025/q2/Q2FY25-Prepared-Remarks-IR.pdf#page=8). The [May call](https://s21.q4cdn.com/812015656/files/doc_financials/2025/q3/Q3FY25-Prepared-Remarks.pdf#page=8) updates the June reading. [See import formats and timing](docs/python-api.md#bring-your-own-documents).

Everything above runs locally. To extract values, sign in to [Claude Code](https://code.claude.com). The next block sends selected passages to Claude Haiku 5.5 using your account. Check your data permissions first. Charges can apply.

```python
sample = orders.preview(subjects=["Cisco"], as_of="2025-03-31")
print(sample.evidence.iloc[0])
print(orders.run(**plan)[["date", "order_growth"]])  # March +29, June +20
```

[Extract a table of guidance ranges](docs/examples/transcripts.md#extract-the-ranges) or [start with SEC filings](#extract-your-own-feature).

## Derive a feature offline

Which chip supplier grew sales outside Apple in FY2025?

| Supplier | Total sales growth | Apple share, FY2024 → FY2025 | Estimated growth outside Apple |
| --- | ---: | ---: | ---: |
| [Cirrus Logic](https://www.sec.gov/Archives/edgar/data/772406/000077240625000014/crus-20250329.htm) | +6.0% | 87% → 89% | −10.3% |
| [Skyworks](https://www.sec.gov/Archives/edgar/data/4127/000000412725000085/swks-20251003.htm) | −2.2% | 69% → 67% | +4.1% |

Skyworks grew sales outside Apple even as total sales fell. Cirrus Logic saw the reverse. These estimates use rounded customer shares from the [four annual filings](stated/samples/suppliers.csv).

Import annual sales and Apple’s share of each supplier's revenue. Each row has a company ID (SEC CIK), fiscal period and publication timestamp.

```python
from stated import Feature
from stated.examples import suppliers

data = suppliers()
sales = Feature.from_table("sales", data)
apple = Feature.from_table("apple_share", data)

outside_apple = sales * (1 - apple)
growth = outside_apple.yoy().compute("growth")
results = data.merge(growth[["cik", "period", "growth"]], on=["cik", "period"])
print(results.dropna(subset=["growth"])[["company", "period", "growth"]])
```

Stated matches each company and fiscal period before doing the math. The first year stays blank because there’s no comparison year. Use your own DataFrame or CSV in `Feature.from_table` to change the inputs.

## Extract your own feature

To try the SEC filing catalog, sign in to Claude Code and set `OPENROUTER_API_KEY` for ranking passages. The first preview downloads the filing catalog (about 158 MB). Stated fetches filing text as needed and stores work locally. The search service logs queries, OpenRouter ranks passages, and Claude Haiku 5.5 reads the selected excerpts. [Preview and run can incur charges](docs/cli.md#read-one-filing).

```python
from stated import Feature

apple = Feature(
    name="apple_share",
    question=(
        "What fraction of annual net sales came from Apple in the latest fiscal year? "
        "Include sales through intermediaries. Return null if the share is undisclosed."
    ),
    type=float, units="fraction of net sales", min=0, max=1, forms=("10-K",),
)

plan = dict(tickers=["SWKS", "CRUS"], start="2025-01-01", end="2025-12-31")
sample = apple.preview(tickers=plan["tickers"], as_of=plan["end"])
print(sample[["company", "apple_share", "explanation"]])
for citation in sample.evidence.iloc[0]:
    print(citation["url"], citation["quote"])
```

Check that the Skyworks passage covers indirect sales. Preview leaves the graph unchanged, so refine your question before starting a run.

```python
print(apple.estimate(**plan, sample=sample))
df = apple.run(**plan)
print(df.pivot(index="date", columns="company", values="apple_share"))
df.to_csv("apple_share.csv", index=False)
```

| Quarter end in 2025 | Cirrus Logic | Skyworks |
| --- | ---: | ---: |
| March 31 | 87% | 69% |
| June 30 | 89% | 69% |
| September 30 | 89% | 69% |
| December 31 | 89% | 67% |

Cirrus filed in May, so its reading changed in June. Skyworks filed in November, so its reading changed in December. Our saved run produced eight rows from four model calls. Rerun to resume or reload. Use a new name to change saved instructions.

Open `apple.review()` to inspect the readings and citations. Stop the viewer with Ctrl+C or [use it in a notebook](docs/python-api.md#review-saved-readings). To calculate growth with your own readings, reuse the offline `sales` input above and run `(sales * (1 - apple)).yoy().compute("growth")` with this new `apple` feature.

## More examples

| Question | What to try | Data needed |
| --- | --- | --- |
| [Which markets drove sales growth?](docs/examples/README.md#where-did-sales-growth-come-from) | Separate China's contribution from the rest of the world. | Included |
| [Did higher prices offset lower volume?](docs/examples/README.md#did-higher-prices-offset-lower-volume) | Compare price, volume, margins and inventory at Chemours. | Included |
| [How do I handle a changing set of rows?](docs/python-api.md#extract-a-table-from-each-filing) | Extract a table with citations for each cell, then filter, sum, join or write a formula. | Live readings |
| [Who grew faster than peers with a similar business mix?](docs/python-api.md#compare-growth-by-business-mix) | Weight peer growth by the company's revenue mix. | [Published features](docs/features.md#read-a-published-release) |

## Use a feature as a factor

A feature can help explain which stocks move together even if it earns no average premium. Run `stated examples factors` to try a two-day example with real geographic exposures and **simulated returns**.

```python
from stated import factor_returns, geographic_exposure
from stated.examples import geography, simulated_returns

areas, totals = geography()
readings = geographic_exposure(areas, totals, country="China")
readings.loc[readings.basis != "destination", "country_share"] = None
daily = factor_returns(readings, simulated_returns(), feature="country_share", normalize=True)
print(daily[["date", "covered", "used", "factor_return", "incremental_r2", "failure"]])
```

Replace `simulated_returns()` with a local CSV path or DataFrame with `date`, `cik` and `return`. Supply decimal close-to-close total returns for every trading date, including a starting date. The latest eligible reading must predate the interval's starting close. Stock returns stay on your machine. See the [factor guide](docs/factors.md) for controls, multiple share classes and timing.

## Status

Stated is early software. Runs are resumable, and the database format can change without migrations. A cutoff includes the whole UTC day. For historical index research, [supply dated constituents](docs/python-api.md#estimate-and-run-a-feature). Stated verifies cited text against the source. Models can still misread a passage or draw on later knowledge. [Review lookahead risks](docs/features.md#lookahead-what-stated-handles-and-what-it-doesnt).

[Python API](docs/python-api.md) · [Feature design](docs/features.md) · [CLI](docs/cli.md) · [Capabilities and limits](docs/capabilities.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License and foundations

[MIT](LICENSE). Retrieval adapts [dsRAG](https://github.com/D-Star-AI/dsRAG) and storage draws on [minDB](https://github.com/D-Star-AI/minDB). See [NOTICE](NOTICE) for attribution. The [filing compilation](https://statedlabs.com/data/) and [published features](https://statedlabs.com/features/) use CC BY 4.0. Source documents retain their own terms.
