# Factors

A feature measures something about a company on a date, such as the share
of revenue from Apple. A company can have more than one listing. To use
the feature as a factor, assign an exposure to each eligible security at
each close. Stocks with similar exposure can move
together even if more exposed stocks earn no extra return on average.

## Try a factor with real exposures

```bash
stated examples factors
```

The exposure is the fraction of revenue assigned to China by destination.
Five companies disclose it. NVIDIA groups China with Hong Kong and assigns
revenue by billing address. It stays in the universe with unknown exposure.
The [two days of returns](../stated/samples/simulated_returns.csv) are
**invented**. We deliberately reverse every move on the second day.

```python
from stated import align_returns, factor_returns, geographic_exposure
from stated.examples import geography, simulated_returns

areas, totals = geography()
sales = geographic_exposure(areas, totals, country="China")
sales.loc[sales.basis != "destination", "country_share"] = None
market = simulated_returns()
panel = align_returns(sales, market, feature="country_share")
print(panel[["date", "cik", "cutoff", "exposure", "return"]])
daily = factor_returns(sales, market, feature="country_share", normalize=True)
print(daily[["date", "used", "factor_return", "incremental_r2"]])
```

On the first day a one standard deviation difference in exposure corresponds
to a −0.80 percentage point difference in fitted returns. On the next day
the slope is +0.80 points. The average slope is zero, yet adding this exposure
to a regression with just an intercept explains 89.1% of the cross-sectional
return variance on each simulated day. The example illustrates why an exposure
can describe shared risk even without an average premium. It provides no
evidence that these relationships hold in the market.

To change the question, try `feature="country_contribution"` instead.
This measures how much sales in China contributed to annual growth. For
the [underlying 10-K figures and calculations](examples/README.md#where-did-sales-growth-come-from),
run `stated examples`.

## Bring your own returns

To try your own data with the five destination exposures, run
`stated examples factors --returns returns.csv`. The sample
covers CIKs 6951, 319201, 820313, 927003 and 1039399. Try trading
days in April or May 2025 to use all five FY2024 readings. The last
cutoff is March 2025. Exposures carry forward until a later reading,
including a missing one, replaces them.

For your own universe, use the `features` extra and the DataFrame from
[`Feature.run()`](python-api.md#estimate-and-run-a-feature) or
[`compute()`](python-api.md#derive-features).
Pass a local CSV path or a pandas DataFrame. Both functions run in memory
without model calls, uploads or writes to the research database.

```python
from stated import align_returns, factor_returns

panel = align_returns(df, "returns.csv", feature="apple_share")
print(panel[["date", "start_date", "cik", "cutoff", "exposure", "return"]])
daily = factor_returns(df, "returns.csv", feature="apple_share")
print(daily[["date", "factor_return", "covered", "used", "failure"]])
```

For example, this file uses invented returns for the two suppliers in the README.

```csv
date,cik,return
2025-04-01,4127,0.002
2025-04-01,772406,-0.001
2025-04-02,4127,0.013
2025-04-02,772406,0.008
```

- **Dates.** Label a return by its ending close. Include every trading date in
  order to infer the previous session across the market. The first date supplies
  the initial close and drops out. To keep the first return or work with selected
  intervals, include a `start_date` column with the starting close for each row.
- **Timing.** The April 2 return starts at the April 1 close. March 31 is the
  latest possible feature cutoff because a reading covers its entire UTC day.
  `cutoff` identifies the matched row in the run and `evidence_at` dates its
  evidence. A new unknown reading or one with unknown availability clears the
  previous exposure. Booleans become 0 or 1.
- **Universe.** Include each listing eligible at the starting close, even if
  its return is missing. Use decimal total returns, including dividends, splits
  and delistings. Leave missing returns blank. Provide the issuer's CIK with or
  without leading zeros. Add a stable `security_id` column for multiple share
  classes. For ticker data, join your symbols to CIKs as of the starting close.
- **Estimates.** Each date gets an equal-weighted regression with an intercept.
  `factor_return` is the slope per unit of exposure. `eligible` counts supplied
  listings, `covered` counts known exposures and `used` counts complete rows.
  A fit needs variation and at least three complete listings plus one per
  control. The two-company example shows alignment and reports
  `insufficient_observations` for the fit.

### Check the fit

Supply one row per `cik` and cutoff `date` in the readings. For a measure
called `share`, provide `share_available` as a timestamp with a time zone
or leave it blank if unknown. Select the column with `feature="share"`
when you have multiple measures.

- `normalize=True` reports the slope per population standard deviation
  of exposure among the listings used on that date. Otherwise the slope
  is per unit. Multiply the raw slope by 0.1 for a ten-point change in a
  share recorded from 0 to 1.
- To adjust for existing exposures, include numeric columns known at the
  starting close in your returns file and pass `controls=["size", "beta"]`.
  Stated fits with and without the new exposure on the same complete rows.
  `incremental_r2` is the additional fraction of return variance explained.
  `overlap_r2` measures the fraction of exposure variance explained by the
  controls. High overlap can make the slope sensitive to small changes.
- Check `failure` and the coverage counts before interpreting a slope.
  Missing estimates stay missing. For separate membership and tradability
  histories or exact close timestamps, use the dated tables below.

For a spreadsheet with a date column and one column per CIK, reshape it first.

```python
returns = pd.read_csv("wide.csv").melt(id_vars="date", var_name="cik", value_name="return")
```

## Measure exposure before the close

Use the [tables example](examples/tables/README.md#select-securities-before-a-close)
to supply trading closes, membership and tradability. For this example use
the [base with business mix](base-layer.md#keep-it-current) and put
ten-digit CIKs in the membership file's `issuer_id` column.

```python
from stated.market import decisions
from stated.exposures import ExposureSpec, exposures

universe = decisions(db, calendar=calendar_id, membership=membership_id,
                     tradability=tradability_id)
wireless = ExposureSpec("business_mix", identity="cik",
                        member="semiconductors_wireless")
for row in exposures(db, wireless, universe):
    print(row.decision.close, row.decision.security_id, row.value,
          row.reason, row.reading_date, row.available, row.member_id)
```

Only use a reading dated on or before the session and supported by
evidence available strictly before its close. If a new reading came out
after the close, the previous eligible one still stands. A reading with
unknown availability makes exposure unknown. An explicit null supersedes
a prior observation. Results retain the definition and reading IDs, and
the member ID where present. Open those records to inspect citations.
This operation reads no returns and makes no graph changes.

For example, P&G's published growth of 4% became available at
20:10:33 UTC on October 22, 2026. At a supplied 20:00 UTC close that day
the previous 0% remained eligible. At the October 23 close, 4% was eligible.
These are retrospective readings. A definition designed later can still
reflect hindsight.

## Fix the comparison before testing it

- Use a full feature definition ID to pin the procedure, or a key for its
  current definition. The default maps `issuer_id` to a graph Entity ID.
  To map a security-level feature by a stable listing key use
  `by="security_id", identity="security_id"`. Ambiguous and absent matches
  get separate reasons. Tickers cannot serve as identity keys.
- Numbers and counts use their stored units. Set `scale=100` to express a
  fraction in percentage points. Boolean true gives 1 and false gives 0.
  Multi-period arrays need a scalar definition first.
- For a category use `category="industrial", reference="consumer"`. They
  give 1 and 0. Other classes fall outside that comparison.
- A set requires a member. For a fully allocated business mix an omitted
  line gets zero. Partial coverage leaves it unknown. Skyworks had 80%
  classified on October 27, 2025, with no wireless line. On July 9, 2026
  its published wireless exposure was 1. This is an estimate from the
  feature run. The 10-K does not give that split.
- Keep rows with a missing numeric value for diagnostics. Do not replace
  them with zeros. The output is in fixed units before normalization or
  regression weighting.

## Define the grid constraint example

This creates a real feature procedure. Use a writable research folder.
Only a dated feature run can supply a reading.

```python
grid = db.define_feature(
    key="grid_power_constrained", type="boolean", author_id="analyst",
    instructions=(
        "As of the cutoff, does the company report a current shortage of grid power "
        "or a utility connection delay limiting operations or expansion at a named site? "
        "Give true for a cited current constraint, false for an explicit statement of "
        "adequate supply or resolution covering the relevant sites, and null when "
        "unclear. General risk language, high prices and future demand alone do not "
        "establish a constraint. Cite the site, timing and exact statement."))
db.schedule_feature(grid.id, start="2026-01-01", every="month")
```

Follow the [feature run example](examples/feature-run/) with your own
subjects and harness, then use `ExposureSpec(grid.id, identity="cik")`.
This definition has no published coverage or measured return effect.

## Estimate one cross section

Install the optional NumPy dependency with `python -m pip install '.[factors]'`
from a checkout. This synthetic example takes one session's eligible
listings. The first control is a sector indicator. Returns are fractions.

```python
from stated.factor_fit import Sample, fit

rows = [Sample(str(i), x, 0.004 + 0.01 * (i % 2) - 0.009 * x,
               controls=(i % 2,), weight=i + 1)
        for i, x in enumerate([0.1, 0.3, 0.4, 0.2, 0.7, 0.8])]
result = fit(rows, controls=1)
print(result.failure, round(result.factor_return, 4))  # None -0.009
```

The baseline fits an intercept and the supplied controls in order. The
second fit adds the candidate. For externally supplied residual returns
use them as the outcome and set `controls=0` for an intercept-only
comparison. Estimates in that case describe the residuals.

Both fits use the same complete rows with finite data and positive
weights. Weights default to one. `eligible` counts input securities,
`covered` counts finite candidate exposures and `used` counts the paired
sample. Missing-field counts can overlap. `normalize=True` centers and
scales the exposure by its weighted standard deviation on that sample.
The stored center and scale apply to the candidate only.

- The daily factor return is the candidate slope per exposure unit.
- `incremental_r2` is the decrease in weighted mean squared error divided
  by the weighted variance of returns. It measures in-sample fit.
- `overlap_r2` measures how much candidate variation the baseline explains.
  `correlations` gives the weighted correlation with each control.
- A failed fit gives a reason and no factor return. Both designs need full
  column rank. The augmented fit needs at least one residual degree of
  freedom. A smallest-to-largest singular value ratio below 1e-8 after
  column scaling signals an unstable fit.

## Estimate daily returns

Use one Source per table and a convention matching the supplied daily
returns. The date in the return table names the ending close. The date
of the exposure, membership, weight and tradability is the preceding
close in the supplied calendar. Include the first decision date in that
calendar. This example uses the wireless exposure above and a separate
security-level control from the [tables example](examples/tables/).

```python
from stated.factors import Experiment, estimate

size = ExposureSpec("size_z", by="security_id", identity="security_id")
experiment = Experiment(wireless, controls=(size,))
days = estimate(db, experiment, calendar=calendar_id, membership=membership_id,
                tradability=tradability_id, returns=returns_id,
                convention="total_simple_usd")
for day in days:
    fit = day.result
    print(day.return_date, fit.eligible, fit.covered, fit.used,
          fit.factor_return, fit.incremental_r2, fit.failure)
```

Give `weight` another exposure for dated positive weights, or omit it for
equal weighting. Use `Experiment(wireless, residual_returns=True)` with
an externally residualized return Source and its convention instead of
supplying controls. Stated cannot verify how those residuals were produced.

An exiting listing stays in its final interval. Supply a delisting return
where appropriate. A missing return reduces the paired sample. Extra
returns outside the selected universe cannot introduce a listing.
`day.excluded` counts tradability exclusions and `day.observations`
retains the exposure, controls, weight and outcome locator for each eligible
security. The final close has no subsequent return in this calendar.

## Check a daily estimate

```python
from stated.factor_validation import validate

checks = validate(days[0], experiment, seed=2026, trials=99)
```

- Supply `sector=0` only when the first control is a sector grouping
  such as a two-sector indicator. For the size-only example leave it
  unset. The check will be unrun. Use a sector grouping that was known
  before the decision close.
- The shuffle reassigns the candidate among issuers within each group
  on complete observations. Listings of an issuer stay together. The
  report retains every shuffled incremental R² and each failed draw.
  With no failed draws, `tail_fraction` counts draws at least as large
  as the observed increment, adding one to the count and denominator.
  This is a daily diagnostic. It does not correct for multiple trials.
- A stable hash of the seed and issuer assigns companies to two groups.
  Each fit uses its own training weights, center and scale. Compare the
  two weighted mean squared errors on the opposite group, then reverse
  roles. The groups can have different sizes. A failed fold has no score.
- For `reread`, supply the corresponding day from a separately defined
  and independently measured feature with issuer names removed. Keep
  the same issuer mapping, controls, weights and outcomes. Both fits
  use the matched sample. The function compares supplied readings.
  It cannot verify the redaction or independence of the reader.

The checks above run locally. Running fresh feature sessions for a
redacted source costs one or more harness calls per selected issuer and
date. Estimate the cost from the sample size, expected input and output
tokens per session, and the rates for your configured harness before
starting. With no second reading this check stays unrun.

## Keep local trials

Freeze the comparison before inspecting later returns. This resolves the
candidate, controls and weight to definition IDs and fixes the holdout
boundary, seed and validation settings. Use an actual sector control
index if available. This example keeps the size control only.

```python
from stated.factor_reports import freeze, run

plan = freeze(db, experiment, holdout="2027-01-04", seed=2026, trials=99)
folder = run(db, plan, calendar=calendar_id, membership=membership_id,
             tradability=tradability_id, returns=returns_id,
             convention="total_simple_usd")
print((folder / "trial.json").read_text())
```

The example writes a new private folder beside the database for each
attempt, including invalid inputs. For `research.sqlite`, look under
`research.sqlite.factors/`. Keep it with the database. Graph exports
exclude these files. Each attempt counts prior saved trials in this
folder, including failures. Deleting reports changes that count.

- `trial.json` gives status, definition dates, frozen settings, layer
  versions, table IDs and hashes. Check status before using an export.
- `exposures.csv` provides each eligible listing's input readings and
  locators. `returns.csv` gives estimates and failures by interval.
- `diagnostics.json` includes paired fits, validation, individual null
  draws and failures. An invalid input can leave only the trial summary.

Holdout labels use the return date. Results flag decision dates before
the candidate definition was written. A holdout already underway when
the settings were frozen is marked retrospective. Neither flag rules
out hindsight. For a genuine later test keep the same plan and use
newly available outcomes. The reader does not enforce blinded access.

## Inspect a saved trial

Compare the baseline and augmented fits for the same return date in
`diagnostics.json`. Use `exposures.csv` to match each listing to the reading
that supplied its exposure. You can inspect the source in `stated ui` by
feature, company and date. If the workspace has since changed, the record
may differ or be unavailable.

### Withhold issuer names from a single reading

Use a separate, newly scheduled definition for the independent reading.
Pass an alias list for **every** selected subject. The subject's full display
name is masked automatically. Include short names, former names, ticker
labels and distinctive products that could give it away. For example, with
a separate test database containing the documents and two subjects:

```python
from stated.feature_runs import run_features
from stated.harness import ClaudeCode

aliases = {first_id: ["Sample Industries", "SAMP"], second_id: ["River Equipment", "RIVR"]}
result = run_features(path, ["exposure_reread"], list(aliases), harness=ClaudeCode(),
                      redactions=aliases, forms=["10-K"], end="2025-12-31")
```

The mask applies to the reader. Search providers receive the original material before masking. Pass `passage_ranges` to bypass search.

Stated masks whole names case-insensitively in the selected passages, hides
the document title, renumbers the displayed offsets and withholds prior set
allocations. A quote containing `[issuer]` is mapped back to the original
text before checking the citation. A partial name token or ambiguous masked
quote fails the check. The retry gets a generic failure message. Original
records, stored citations and the local run report still identify the issuer.

This is a control for name recognition. It cannot guarantee anonymity.
Check the aliases, boilerplate, distinctive numbers, instructions and product
descriptions in advance. Document selection happens before masking and can
use the usual search and embedding providers. Only send cleared data to
providers. For a controlled trial, use local excerpts, offline retrieval
and a fresh harness request with tools disabled. Estimate one request for
each new document and feature due, plus up to one answer retry. Provider
charges or plan usage depend on the harness. Compare the new definition
on the same names and dates with `reread`. Report missing and failed fits.

The matched comparison starts from observations used by the original
estimate. `absent` counts listings with no row in the other sample.
`unknown` counts rows present without a numeric exposure. Along with
`matched`, they sum to `original_used`. For example, if 20 observations
were used, one listing was missing and one had an unknown reading, both
fits use the same 18 observations. Never replace those gaps with zero.
Check the diagnostics for both fitted returns, incremental R² and failures.
The exposure CSV holds separate
columns for the second exposure, reason, record ID and availability time.
The comparison cannot establish that the definitions were designed or
read independently. Keep the masking rules and selection criteria alongside
the experiment.
