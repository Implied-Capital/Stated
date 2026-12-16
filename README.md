# Stated

**Build point-in-time features from unstructured data in Python.** Ask the same question across companies and dates. Bring earnings calls, news or research notes, or start with our SEC filings dataset. Get a pandas DataFrame and trace each reading to the source.

For example, "How wide was management’s full-year earnings guidance? Extract the low and high from a call, then divide the spread by the midpoint."

| Earnings call | Adjusted EPS guidance | Relative width |
| --- | ---: | ---: |
| General Motors · FY2023 | $6.00–$7.00 | 15.4% |
| Pfizer · FY2026 | $2.95–$3.05 | 3.3% |
| Accenture · FY2022 | Basis unspecified | Unknown |

[See the source links and calculation](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/transcripts.md). These are historical disclosures. The calls happened at different points in the companies’ fiscal years.

## Install

Use Python 3.12+ with SQLite 3.51.3+ and FTS5. If your Python ships an older SQLite, [use a uv-managed Python](https://github.com/Implied-Capital/Stated/blob/main/CONTRIBUTING.md#develop-locally).

```bash
pip install stated-ai
```

If the release is not yet available on PyPI, install from GitHub with `pip install git+https://github.com/Implied-Capital/Stated.git`.

## Extract your own feature

**How much of each supplier’s revenue came from Apple?** Preview the answer for Skyworks, then track both Skyworks and Cirrus Logic using the 10-Ks available at each quarter end.

Sign in to [Claude Code](https://code.claude.com) and set `OPENROUTER_API_KEY`. The first preview downloads the SEC filing catalog (about 158 MB). The search service logs queries, OpenRouter ranks passages, and Claude Haiku 5.5 reads the selected excerpts. [Preview and run can incur charges](https://github.com/Implied-Capital/Stated/blob/main/docs/cli.md#read-one-filing).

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

sample = apple.preview(tickers=["SWKS"], as_of="2025-12-31")
print(sample[["company", "apple_share", "explanation"]])
for citation in sample.evidence.iloc[0]:
    print(citation["url"], citation["quote"])
```

Check whether the Skyworks quote covers indirect sales. Preview saves no values, so you can refine the question before running it across dates.

```python
plan = dict(tickers=["SWKS", "CRUS"], start="2025-01-01", end="2025-12-31")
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

Cirrus filed in May, so its reading changed in June. Skyworks filed in November, so its reading changed in December. Our saved run produced eight rows from four model calls. The Skyworks preview is a separate call. Rerun to resume or reload. Use a new name to change saved instructions.

Run `apple.review()` to inspect the readings and citations. Stop the viewer with Ctrl+C or [use it in a notebook](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md#review-saved-readings).

## Bring your own text

Try two Cisco earnings calls, then replace `transcripts()` with a DataFrame or CSV path. You can import, search and count the required readings locally.

```python
from stated import Documents, Feature
from stated.examples import transcripts

calls = Documents("earnings call", db="cisco-calls.sqlite")
calls.add(transcripts())
print(calls.search("orders", as_of="2025-03-31")[["title", "text"]])

orders = Feature("order_growth", "What year-over-year change in product orders did management "
                 "report? Return 5 for 5% growth, or null if missing.",
                 float, units="percent", documents=calls)
plan = dict(subjects=["Cisco"], start="2025-01-01", end="2025-06-30")
print(orders.estimate(**plan))
```

Use one row per document with `subject`, `available` and `text`. You can also supply a `cik` instead of a subject ID, or a `path` instead of text. March sees only [Cisco’s February call](https://s21.q4cdn.com/812015656/files/doc_financials/2025/q2/Q2FY25-Prepared-Remarks-IR.pdf#page=8). The [May call](https://s21.q4cdn.com/812015656/files/doc_financials/2025/q3/Q3FY25-Prepared-Remarks.pdf#page=8) updates the June reading. [See import formats and timing](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md#bring-your-own-documents).

To extract values, sign in to Claude Code. Preview and run send selected passages to Claude Haiku 5.5 and can incur charges. Check your data permissions first.

```python
sample = orders.preview(subjects=["Cisco"], as_of="2025-03-31")
print(sample.evidence.iloc[0])
print(orders.run(**plan)[["date", "order_growth"]])  # March +29, June +20
```

## More examples

Run `stated examples` to try the included data without a login, downloads or model calls. Use `stated demo` to inspect a disclosure in your browser.

| Question | What to try | Data needed |
| --- | --- | --- |
| [Did sales outside Apple grow?](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/README.md#did-sales-outside-apple-grow) | Combine annual sales and Apple’s share of revenue to compare Skyworks and Cirrus Logic. | Included |
| [How wide was earnings guidance?](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/transcripts.md) | Run `stated examples transcripts` for eight calls or [extract ranges from your own transcripts](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/transcripts.md#extract-the-ranges). | Included |
| [Which markets drove sales growth?](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/README.md#where-did-sales-growth-come-from) | Separate China's contribution from the rest of the world. | Included |
| [Did higher prices offset lower volume?](https://github.com/Implied-Capital/Stated/blob/main/docs/examples/README.md#did-higher-prices-offset-lower-volume) | Compare price, volume, margins and inventory at Chemours. | Included |
| [How do I handle a changing set of rows?](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md#extract-a-table-from-each-filing) | Extract a table with citations for each cell, then filter, sum, join or write a formula. | Live readings |
| [Who grew faster than peers with a similar business mix?](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md#compare-growth-by-business-mix) | Weight peer growth by the company's revenue mix. | [Published features](https://github.com/Implied-Capital/Stated/blob/main/docs/features.md#read-a-published-release) |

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

Replace `simulated_returns()` with a local CSV path or DataFrame with `date`, `cik` and `return`. Supply decimal close-to-close total returns for every trading date, including a starting date. The latest eligible reading must predate the interval's starting close. Stock returns stay on your machine. See the [factor guide](https://github.com/Implied-Capital/Stated/blob/main/docs/factors.md) for controls, multiple share classes and timing.

## Status

Stated is early software. Runs are resumable, and the database format can change without migrations. A cutoff includes the whole UTC day. For historical index research, [supply dated constituents](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md#estimate-and-run-a-feature). Stated verifies cited text against the source. Models can still misread a passage or draw on later knowledge. [Review lookahead risks](https://github.com/Implied-Capital/Stated/blob/main/docs/features.md#lookahead-what-stated-handles-and-what-it-doesnt).

[Python API](https://github.com/Implied-Capital/Stated/blob/main/docs/python-api.md) · [Feature design](https://github.com/Implied-Capital/Stated/blob/main/docs/features.md) · [CLI](https://github.com/Implied-Capital/Stated/blob/main/docs/cli.md) · [Capabilities and limits](https://github.com/Implied-Capital/Stated/blob/main/docs/capabilities.md) · [Contributing](https://github.com/Implied-Capital/Stated/blob/main/CONTRIBUTING.md) · [Security](https://github.com/Implied-Capital/Stated/blob/main/SECURITY.md)

## License and foundations

[MIT](https://github.com/Implied-Capital/Stated/blob/main/LICENSE). Retrieval adapts [dsRAG](https://github.com/D-Star-AI/dsRAG) and storage draws on [minDB](https://github.com/D-Star-AI/minDB). See [NOTICE](https://github.com/Implied-Capital/Stated/blob/main/NOTICE) for attribution. The [filing compilation](https://statedlabs.com/data/) and [published features](https://statedlabs.com/features/) use CC BY 4.0. Source documents retain their own terms.
