# Risk statistics

The [US Equity Risk Model technical specification](risk-model-spec-v3.pdf) describes the covariance model and its evaluation. The original covariance comparison used actual future earnings dates. Section 10 reports the cost of estimating those dates from information available at each close, in the tuning period and the test period. Sections 17–20 cover portfolio VaR, expected shortfall and the evidence on extreme losses. The US portfolio study omitted the earnings calendar. The [LaTeX source](risk-model-spec-v3.tex) includes the figures and tables.

Install the risk extra (NumPy, SciPy and pandas) from a checkout with `python -m pip install '.[risk]'`. They operate on supplied arrays. No data feed, graph, agent, separate repository or hosted service is required. Use a held-out period to test whether map inputs improve your forecasts.

## Estimate sample covariance

```python
import numpy as np
from stated.risk import shrinkage

observations = np.random.default_rng(17).normal(size=(15, 64))
covariance = shrinkage.qis(observations)
assert covariance.shape == (64, 64)
np.testing.assert_allclose(covariance.trace(), observations.var(axis=0, ddof=1).sum())
```

Rows are observations, columns are variables. Quadratic-inverse shrinkage keeps the sample eigenvectors and total variance. The output is in squared input units. By default the routine subtracts the sample mean and uses one fewer degree of freedom than the row count. Supply finite, aligned observations. Missing data, insufficient rows and samples with no variation raise an error. The caller chooses the historical window. See [NOTICE](../NOTICE) for the source of the shrinkage implementation.

## Compare forecast losses

```python
from stated.risk import stats

returns = np.ones((80, 2))
first = np.ones_like(returns)
second = 2 * first
summary = stats.family_summary(first, returns)
assert summary["scored"] == 160 and summary["loss"] == 1
comparison = stats.diebold_mariano(stats.qlike(first, returns), stats.qlike(second, returns))
assert comparison["paired"] == 160 and comparison["mean_diff"] < 0
```

These are synthetic arrays. For a real comparison, align each variance forecast with the subsequent return over the same horizon. Columns must refer to the same portfolios in both arrays. Supply variance in squared return units. The loss is the natural log of forecast variance plus squared realized return divided by forecast variance. A smaller loss is better.

Invalid or missing returns, nonpositive variance and nonfinite inputs are excluded and counted. Calibration is the root mean square of returns divided by forecast volatility. The per-portfolio summaries require 60 observations by default. A paired comparison uses only cells scored by both models, averages loss differences within each date and gives each covered date equal weight. Negative differences favor the first array.

The Newey–West standard error uses the sequence of covered dates. Choose lags appropriate for the horizon and inspect gaps. With fewer than ten covered dates or too many lags the standard error is unavailable. A constant difference, as above, has zero standard error and no test statistic. Missing statistics are NaN. These checks establish numerical behavior on fixtures. Held-out evaluation on real data remains open.

## Run the full model

From a checkout, run `python docs/examples/risk/main.py`. The [offline example](examples/risk/main.py)
builds a market with 62 listings, including two share classes of the same
issuer, and supplies all the optional inputs. It prints the last two
covariance forecasts and scores earlier forecasts against subsequent
simulated returns.

```python
from stated.risk.model import MainModel
from stated.risk.scorecard import summarize

model = MainModel(market, closes, convention="total_simple_usd",
                  mix=mix, events=events, schedule=schedule, options=options, deals=deals)
for forecast in model.forecasts():
    payload = forecast.export()
scores = summarize(model.scorecard(score_from=60))
```

Each run starts fresh. Supply a [market panel](../stated/risk/universe.py)
with increasing trading dates and one UTC closing timestamp per date.
Columns correspond to stable security IDs. Give each column an issuer ID
(shared by sister classes), ticker, industry, group and sector valid for the
run. The model assumes those classifications are fixed. Avoid assigning
today's classifications to an earlier universe. Membership, capitalization,
fractional returns and each characteristic are arrays indexed by close and
security. Returns end at that close. Use NaN for unknown returns, including
late prices. Supply only inputs observable by that close. Stated cannot
verify timestamps on bare arrays.

The [default styles](../stated/risk/model.py) cover size, beta, residual
volatility, momentum, reversal, liquidity, dividend yield, value, earnings
yield, leverage, profitability and growth. Supply the raw measurements or
select a subset with `styles=`. The model standardizes each across that
day's members and estimates additional exposures beyond two standard
deviations on either side. Learning requires 50 valid returns by default.

Optional inputs can be omitted. The complete example shows the column names
and units. Keep dates and security order aligned across all inputs.

- `BusinessMix.from_store(store, market, closes)` reads all lines of the
  `business_mix` feature, matching issuer CIKs to the panel's `company`
  column. Keep leading zeros. Both share classes can use the same disclosure.
  Use `lines=` to pass a mapping of line names to unscaled member
  [exposures](../stated/exposures.py) for another identity field or feature.
  Only allocations with a reported total of one and evidence available
  before the close enter the model. Partial reports leave the prior mix
  unchanged. The first eligible reading establishes the mix. Each subsequent
  complete disclosure gets half the weight by default. Reports
  retain the latest contributing member IDs. In **Risk**, the business
  mix table shows the weights used by the model and links to that disclosure.
  Blended weights can differ from the most recent reported shares.
  Alternatively pass a [BusinessMix](../stated/risk/business.py) with dated vectors. The model
  combines the company's classification with industries inferred from the
  lines it sells. It also uses revenue overlap to estimate how closely
  companies move together. Missing records leave the original classification.
- Pair a realized release matrix with a [Schedule](../stated/risk/schedule.py).
  For releases, `unit` is the security column, `row` is the reaction day
  indexed from `trading_days()` and `late` marks an after-close release.
  Include past releases for fitting. The built-in US calendar supports
  forecasts from 2018 through 2028 with history from 2015. A notice's
  `known` row is the first eligible close. Supply notices as tables named
  by source: `all` for filings and newswires, `every` for those plus the
  dates a prior results release gave for the next one, and `pages` for
  dates from a company's own website. Mark a website row `standing` when
  it comes from a list of coming events, which can show a date before the
  previous release. The schedule uses prior release patterns and these
  notices. The adjustment for the absence of an expected notice is off
  by default. It did not lower test-period loss. Pass `silence=True` with
  `coverage` to enable it. Realized events enter learning only when
  observed.
- [Options](../stated/risk/options.py) require the schedule. Supply a DataFrame
  with trade and expiry panel rows (`tau`, `u_row`), inclusive `n_days`,
  security `col` (use the security count for the index), quoted variances
  `nu_fair` and `atm_total_var`, and `event_today`. The snapshot-to-close
  variance `rv_first` must be known at that close. Full realized variance
  `rv` and subsequent event count `events_after` train only after the window
  matures. The index corresponds to the largest 500 members by capitalization.
- [Pending acquisitions](../stated/risk/acquisitions.py) take dated terms
  and a closing price matrix. Start each episode at the first eligible
  panel row and end it at the first row where those terms no longer apply.
  Use `episodes` to derive these from readings or supply episodes directly.

To use the [acquisition filings](map.md#acquisition-filings) in the base,
open your database at the last date you want to include. The panel's
company IDs must be ten-digit SEC CIKs. Supply unadjusted `prices` by
`security_id` and `date` with a `close` column, and company metadata
with `cik`, `name` and `former_names` (a JSON array of objects with a
`name`, or an empty array encoded as `"[]"`).

```python
from stated import RecordStore
from stated.risk.acquisitions import readings, episodes

with RecordStore("research.sqlite", as_of="2026-11-30", read_only=True) as db:
    filings = readings(db)
deals = episodes(market, filings, prices=prices, meta=companies)
```

Pass `deals` to `MainModel`. The reporting company must be the target
of a signed agreement to start a period under the default settings.
A later amendment can change the terms. The default 500-session limit
bounds model use and says nothing about the legal outcome. Use
`record_id` to inspect the exact evidence behind an input. A combined
reading may first be usable after the initial filing, because the reader
also saw later material.

### Reproduce the acquisition screen

Install the risk extra. The [selector](../stated/risk/acquisition_candidates.py)
takes filing metadata, a mapping from SEC accession to the document IDs
of the report and its exhibits, and the first and last membership dates
for each CIK. Use Eastern calendar days for membership. Include all
matching forms and reports in the lookback, even when the catalog lacks
their text. Those matches can affect later selections.

This example uses invented identifiers. The form on Tuesday selects
Monday's report. The report cannot enter a form-selected signal before
Tuesday's filing.

```python
from datetime import date, datetime
from stated.risk.acquisition_candidates import Filing, announcements

cik = "0000000001"
reports = [
    Filing(cik, "0000000001-26-000001", "8-K",
           datetime.fromisoformat("2026-01-05T20:00:00Z"), frozenset({"1.01"})),
    Filing(cik, "0000000001-26-000002", "425",
           datetime.fromisoformat("2026-01-06T15:00:00Z")),
]
catalog = {reports[0].accession: ["report", "exhibit"]}
membership = {cik: (date(2025, 1, 1), date(2026, 1, 31))}
job, = announcements(reports, catalog, membership)
assert job.key == "0000000001_20260106"
assert job.documents == ("report", "exhibit")
assert job.selection()["trigger"]["published"] == "2026-01-06T15:00:00Z"
```

For follow-ups, pass `followups` the reports, catalog, trading dates,
target windows and the set of announcement keys already read, including
readings where the result was `none`. Build the windows with
`target_windows(readings(db), market.dates)` from the readings known
so far. To reproduce a security panel's price eligibility, use
`deals[["cik", "start", "end"]].itertuples(index=False, name=None)`
from the `episodes` example instead. Recompute after each batch because
a termination can remove later reports from the list.

The historical replay used the original membership, filing metadata,
document catalog and final target windows. All 1,440 announcement keys
and 132 final follow-up keys matched, including the document IDs for
each. An additional 37 follow-ups had been read in earlier rounds before
the windows changed. Those readings explain why the original run had
1,609 results before validation. The replay checks which documents were
selected. It does not measure the accuracy of the interpretations.

The [research scorecard](../stated/risk/scorecard.py) includes individual
stocks, benchmarks, share-class pairs, hedges, the joint return distribution
and other portfolios. It uses non-overlapping 21-session windows, summing
daily returns and skipping missing observations within a window. The
[paired report](#paired-evaluation) uses its own matching rules and
overlapping windows. Keep these evaluations separate.

## Supply exposures directly

The [engine](../stated/risk/engine.py) uses the preceding close's exposures
when learning from a return. The [forecast interface](../stated/risk/forecast.py)
emits both the next session and the next 21 trading sessions at each close.
It needs NumPy and supplied observations. It can run without a graph.

```python
import json
import numpy as np
from stated.risk.forecast import Session, walk_forward

closes = ("2026-01-02T21:00:00Z", "2026-01-05T21:00:00Z")
x = np.array([[1, 1, -1], [1, 0, 1]], dtype=float)
sessions = [
    Session(closes[0], ("A", "B"), x, {}, {}),
    Session(closes[1], ("A", "B"), x, {"A": (0.01, closes[1]), "B": (-0.02, closes[1])}, {}),
]
for forecast in walk_forward(sessions, factors=("market", "industrials", "size"),
                             blocks=("market", "industry", "style")):
    print(forecast.close, forecast.horizon, forecast.diagnostics["returns_used"])
    payload = json.dumps(forecast.export(), allow_nan=False)
```

This two-stock example gives four forecasts. The first pair starts from
the prior. The second uses both returns. In real use supply every trading
close, in order, and finalize each forecast before reading later returns.
The return mapping gives the fractional close-to-close return and when it
became known. Only a final price known at that close enters that update.
An earlier timestamp is inconsistent. Late, missing and date-only rows
are skipped and counted without retroactive changes. Do not backdate a
late feed. The last interval of an exiting security can still inform
the model.

Each versioned export includes UTC cutoff, horizon, security and factor
ordering, settings and diagnostics. In `stated-factor-v2`, covariance is
`X @ F @ X.T + D` in squared fractional return units. Begin D with the
specific variances on the diagonal. For each `[rows, correlation]` in
`peer_blocks`, use the correlation times the outer product of those
stocks' specific standard deviations for the corresponding square block.
Earlier files without peer blocks have diagonal D. Use
`forecast.covariance()` to reconstruct the matrix in memory.

For forecasts from a Panel, inspect `settings["components"]` in order to see
how the inputs were constructed. Dated industry, style and revenue columns
retain their exposure settings and definition IDs. Named relationships
record the directed pairs and identity field. A schedule records the date
definition, and a residual component records its window. These choices
remain visible on dates without a qualifying reading. Event forecasts
also specify their prior and peer list.

Hand-built panels start with an empty component list. Direct
`walk_forward` calls only receive arrays and omit that field. Keep the
input versions and construction rules with the experiment in either
case. Older exports used the label `stated-conventional-v1` even for
expanded panels. The old label alone cannot identify a baseline.

Both interfaces default to [settings.main()](../stated/risk/settings.py).
Factor variances use a 10-update fast half-life (five for the market),
specific variances use 30, and correlations use 40 and 120. The model
learns from large moves. With at least 100 sufficiently observed stocks
and 250 updates, it can estimate up to 15 additional shared movements
from up to 750 past sessions, with a 180-session half-life.
To test a three-session response after earnings by size of the release
move, pass `config=settings.main(ev_after=3, ev_after_cuts=(0.5, 2.0),
ev_after_deals=False)`. This setting excludes pending deal targets from
that adjustment. The default keeps that additional response off.

## Supply a conventional panel

Use the [trading closes and security mappings](examples/tables/README.md#select-securities-before-a-close)
and [dated features](factors.md#measure-exposure-before-the-close) for each
industry and style. This example uses the example table's two sector labels
as coarse industries. All inputs can come from user tables without a map.

```python
from stated.exposures import ExposureSpec
from stated.risk.panel import panel

groups = {
    "industrial": ExposureSpec("sector", identity="issuer_id", category="industrial", reference="consumer"),
    "consumer": ExposureSpec("sector", identity="issuer_id", category="consumer", reference="industrial"),
}
size = ExposureSpec("size_z", identity="security_id", by="security_id")
inputs = panel(db, calendar=calendar_id, membership=membership_id,
               tradability=tradability_id, returns=returns_id, convention="total_simple_usd",
               industries=groups, styles={"size": size})
for forecast in inputs.forecasts():
    print(forecast.close, forecast.horizon, forecast.diagnostics["updates"])
```

The market column is one. Industries take dated indicators or fractions
of revenue. For the latter use a separate business mix member per line,
as in the [wireless example](factors.md). A total over 100.5% fails the
check. Unallocated share stays unallocated. Any retained classifications
are fixed by the declarations in `industries`, including the order.
To compare the two approaches, build a second panel with the same
calendar, membership, flags, returns and styles.

Styles are centered and divided by the population standard deviation
across covered listings at that close. A constant style gives zero loading.
For a missing style or industry the model omits that loading, recording
the affected listing and reason in `diagnostics["missing"]`. The export
also gives excluded listings, unclassified securities, issuer mapping
and the IDs of feature readings used. Effects on risk are estimated from
past observations. An unclassified listing still has market and specific risk.

Use the same convention for every session. Verify `updates` before evaluating
the model. The small table example uses a retrospective returns release,
so those prices cannot train the earlier forecasts.

## Explain one realized session

Save the one-session forecast before observing returns. Pass a mapping
from its security IDs to realized fractional returns for the following
interval. Continuing the two-stock example above, the first forecast is
the prior for January 5.

```python
from stated.risk.attribution import explain

prior = next(walk_forward(sessions, factors=("market", "industrials", "size"),
                          blocks=("market", "industry", "style")))
rows = explain(prior, {"A": 0.01, "B": -0.02})
assert abs(sum(rows["A"]["contributions"].values()) - 0.01) < 1e-12
```

The posterior factor moves use the observed subset and the prior
covariance. The market, industry, style, peers and unnamed shared blocks
take their exposure-weighted moves. **Own** is each stock's remaining
specific move. An absent factor block contributes zero by construction.
The conventional example above has no peer or unnamed shared columns.
The six numbers form a statistical decomposition. A contribution cannot
establish what caused a stock to move.

`variances` gives each block's prior variance. Add the separate
`cross_terms` to recover the prior stock variance. For the full model and
forecasts with peer correlations, attribution estimates each issuer's
shared move using only other issuers' returns, leaving out its sister
classes too. These forecasts report one aggregate covariance adjustment.
The simple example reports twice the covariance for each pair.
A missing return does not enter the fit and gets no attribution.
The mapping must refer to the correct interval and convention. The
function cannot check the dates of bare numbers.

## Paired evaluation

Choose the first forecast close, final outcome date, evaluation families, minimum
calibration count and lag length before looking at held-out returns. Save both
forecast sequences first. Supply the complete ordered trading calendar, including
the last outcome. For example, with two lists of Forecast objects and a Panel:

```python
from stated.risk.scoring import Evaluation, compare
rules = Evaluation("2025-01-02", "2025-06-30", min_obs=60, lags=5)
scores = compare(baseline, candidate, panel.sessions, rules,
                 portfolios={"spread": {"A": 0.5, "B": -0.5}})
```

Each family gets separate one- and 21-session QLIKE and calibration results.
The outcome is the sum of daily fractional returns with fixed position weights,
without compounding. This matches the model's additive horizon convention.
Use final observations for scoring, including late reports. Learning still
uses only timely observations. Missing either forecast, any constituent return
or either positive variance removes the cell from both scores.
The excluded count includes listings outside the universe on particular dates.
A missing forecast is counted once per starting date. A window too short for
the horizon is marked unrun.

The primary comparison is the daily mean paired loss difference, candidate
minus baseline, averaged over dates. Negative favors the candidate. The
Newey–West standard error uses at least horizon minus one lags on the sequence
of days with matches. It is unavailable for fewer than ten days or as many
lags as observations. Check coverage and dispersion before interpreting a
difference, especially for sparse families and overlapping outcomes.

## Portfolio losses

Install the risk extra. Pass fixed books to `reports.save` for the local Risk view
or read a loss distribution for each close in Python.

```python
from stated.risk.tails import portfolio_risk

books = {"spread": {"A": 0.5, "B": -0.5}}
paths = portfolio_risk(panel.forecasts(), panel.sessions, books)
loss = paths["spread"][1][-1]  # last close, next session. Use 21 for the longer horizon.
if loss is not None:
    var, expected_shortfall = loss.tail(.99)
    print(var, expected_shortfall, loss.probability(.05), loss.fitted)
```

Loss is the negative of the fixed-weight additive return. A 99% VaR of 0.02
means the model assigns a 1% chance to losing more than 2% of the capital
base used for the weights. Expected shortfall averages the worst 1%.
Shorts retain their signs. Missing positions or invalid variance give no estimate.

Each horizon uses its own covariance forecast, including peer correlations.
`variance` retains that portfolio variance. `scale` is the reference standard
deviation of a zero-mean [skewed Student t](https://users.ssc.wisc.edu/~behansen/papers/ier_94.pdf).
The fit uses past portfolio losses divided by their preceding forecast volatility.
Recent volatility surprises, selloffs in the holdings and how much positions
moved together during declines adjust the scale. This models stress separately
for each book. It cannot give joint loss probabilities across books.

Every 126 sessions, fit up to 3,780 completed windows using returns known
at their own closes. Array inputs assume prices available at the close.
The 21-day fit downweights overlap and adjusts for persistent scale errors
with a 504-session half-life. Before 252 usable windows or without variation,
the prior alone applies (symmetric t, six degrees of freedom). The short
simulated comparison uses this prior throughout.

### How the 21-day forecast handles changing volatility

Starting in 2000, combine the direct estimate with a market projection.
Pass `monthly_dynamics=False` to `portfolio_risk` to reproduce the direct
fit. The one-day law and the covariance forecast are unchanged. Use a
broad equity universe. A narrow selection makes the market proxy less useful.

Compute each book's signed correlation ρ with the equal-weight market using
the 21-day forecast including peer blocks. For the observed market loss r,
update daily variance v by 0.0125 L + 0.9025 v + (0.04 + 0.09 I[r > 0]) r².
L is mean squared loss through the current close, switching to an exponential
average with gain 1/504 after 504 observations. This asymmetric GARCH recursion
lets early losses raise variance later in the month. Holding L fixed and
assuming symmetric standardized daily shocks gives persistence 0.9875.
Sum the next 21 expected variances by geometric mean reversion. A missing
market return advances the recursion in expectation and skips that close's
adjustment. Require 126 timely market observations in the past 504 sessions.

Let B be the average of one and the projected to native market variance
ratio clipped to [0.25, 4]. Let S be the square root of B times native market
variance divided by 21 times trailing 504-session mean squared market loss,
clipped to [0.5, 2]. Set M = B exp(0.19) S^(-0.27) and R = exp(0.07) S^(-0.23).
Multiply the original book variance by A = ρ² M + (1 − ρ²) R to obtain the
prior variance. A rising market share affects a hedge differently from a
long portfolio. For u = ρ √(M/A) use prior loss skew u (0.08 + 0.23 u²).
Blend log standard deviation and skew with the direct fit, giving the
prior weight 1,260 / (1,260 + completed fit windows). Retain the book's
fitted degrees of freedom. `market_correlation` and `monthly_weight` expose
the original correlation and the prior weight. This is a terminal loss
approximation. It does not simulate a particular path or identify a crash date.

The [multiperiod VaR literature](https://doi.org/10.1111/joes.12522)
motivates propagating asymmetric shocks. The numerical prior is an
experimental estimate from [French US industry returns](https://mba.tuck.dartmouth.edu/pages/Faculty/ken.french/Data_Library/det_12_ind_port.html).
The recursion rounds a Student-t fit on 1950–1999. The scale corrections
approximate regressions of forward 21-session sums of squared moves on
relative volatility using 1927–1999 market and residual forecasts. The skew
curve summarizes joint market and residual terminal shocks from those years.
Those historical data are revised. Transfer to other universes is uncertain.

### Calibrating the forecast probabilities

After 504 usable *fitted forecasts* have matured, learn where subsequent
losses fell in those forecasts. Each probability rank uses the law issued
at its original close. A regularized multinomial model adjusts the odds of
large gains and losses using signed portfolio shocks, equal-weight market
moves, recent shock sizes and, for one day, Friday closes. Market moves
require timely returns for at least 80% of the prior universe. A missing
market signal receives a neutral value. Refit every 126 closes, discounting
21-day overlap as in the reference fit.

Every 21 closes, weight the correction by its past predictive performance.
Use the [censored log score](https://doi.org/10.1016/j.jeconom.2011.04.001)
with the middle 80% grouped together, a 756-session half-life and a
Beta(1.5, 2.5) prior on the weight. Only outcomes already realized enter
this step. The same convex mixture determines all thresholds, VaR and ES.
ES integrates the skew-t within each probability interval, including
fractional intervals. The correction can move probability between gains
and losses. Its final law need not have the reference mean or volatility.
Use `loss.calibrated` for the fit count and `loss.calibration_weight` for
the mixture weight. Exported bin edges use exceedance probability, starting
with the largest losses. No return forecast is an input or an output.
The Risk view can switch the probability column among losses above 1%,
2%, 3%, 5%, 10% and 20%. Python accepts any finite threshold.

Treat extreme probabilities as experimental extrapolations. Even 252 overlapping
21-day windows contain very few independent losses. The held-out checks include
prior forecasts and use final observations. Quantile loss penalizes both overly
wide and overly narrow thresholds. The Brier score averages squared probability
errors for losses above 5%. Lower scores are better on the same sample.

The excess ratio compares total losses beyond each forecast's 99% VaR to
the sum of 0.01 × (ES − VaR). A ratio of two means twice the predicted
excess loss. This checks frequency and severity together. Zero breaches
give zero excess even when the forecast is accurate in expectation.
Compare both models on all matched dates and again after selloffs.
For each of five sessions through the forecast close, divide the timely
equal-weight market loss by the preceding baseline forecast volatility
of the full prior universe. Require all five estimates and a sum above
1.5 × √5. A late return may count as an outcome but cannot define a selloff.
The selloff cutoff labels an evaluation subset and never switches the model.

For each 21-session book, Risk also groups breaches whose realized return
windows overlap, joining chains of overlaps. It reports the largest group
by total excess loss, including its share of the entire period's excess.
Its dates run from the first realized return through the final outcome.
A single shock can create many breaches. A cluster can also contain more
than one shock. These groups do not count independent events.

The rate range scores every 21st forecast close, starting separately at
each of the 21 offsets. Missing outcomes leave gaps in that calendar.
The range covers offsets with at least one matched outcome. It describes
sensitivity to the starting date, with no confidence guarantee.

### Evidence of underestimated losses

For a fixed book, evaluation period, horizon and subset of closes, the
[e-backtest](https://sas.uwaterloo.ca/~wang/papers/2025Wang-Wang-Ziegel-MS.pdf)
checks two conditional bounds together. The probability of exceeding VaR is
at most 1%, and expected loss in excess of that threshold is at most
0.01 × (ES − VaR). The second bound concerns the pair of forecasts.
It does not isolate a mistake in ES.

Use two signals X, the breach indicator times 100 and positive excess loss
divided by its forecast amount. Each has conditional expectation at most
one under these bounds. For each signal and stake b in 0.0025, 0.01 and
0.04, multiply 1 + b(X − 1) across nonoverlapping windows. The stakes
represent modest to large departures, equivalent for breaches to rates
of about 1.25%, 2% and 5%. Average the products over signals, stakes and
all horizon offsets. Keep the original session indices even when examining
only selloffs. An empty offset contributes one. For an issued pair with
a missing outcome use zero for both signals, the most conservative values.
The other scores omit missing outcomes. Computation uses logs and caps the
reported e-value at 10¹⁰⁰.

This average has expectation at most one for a fixed endpoint under the
conditional bounds, including conditional on the preceding realized history.
No independence across offsets is needed. By Markov's inequality, a value of
20 or more has probability at most 5% for one prespecified comparison.
This guarantee requires honest prospective selection, including the book,
model, endpoints and subset. Do not apply it to the largest value after
scanning rows or changing the endpoint. A low value may reflect very little
data. It gives no assurance against overestimating risk.

## Save a local comparison

```python
from stated.risk.reports import save
folder = save("research.sqlite", conventional_panel, alternative_panel, rules,
              label="Add revenue shares", inputs={"sources": source_ids, "version": "trial-1"})
```

Supply two panels or two `MainModel` instances with identical trading closes, listings and returns. Include
the input versions, definition IDs and selection rules in `inputs`. Pass
`portfolios` for fixed books or `config` for shared engine settings.
Stated writes a new folder beside the database under `research.sqlite.risk/`.
Each pair of forecasts is written before any scoring. The settings go into
`plan.json`, scores into `summary.json` and subsequent daily outcomes into
separate files ending in `-moves.json`. The last forecast has no outcome.
A failed comparison leaves no partial report. This is a local batch replay.
The timestamps record when the run was saved and cannot establish that a
historical experiment was preregistered. Keep the entire folder private when
the inputs or derived results have sharing restrictions.

Open **Risk** in `stated ui` for the same research folder. Choose the saved
comparison, close, horizon, security and second listing. The pair statistics
use the candidate model. Volatilities cover the selected horizon without
annualization. The one-day view shows the next observed return, six components
and their prior variances. Open a reading to inspect its evidence. The score
table covers the full evaluation window for that horizon, independent of the
selected pair. Archived scores stay fixed even if a linked graph record changes.

## Revenue and customer links

With `mix` a mapping of labels to unscaled business-mix member ExposureSpecs
and `baseline` a conventional Panel, add one component at a time.

```python
from stated.risk.structure import Pair, customers, revenue

shares = revenue(db, baseline, mix)
similar = revenue(db, baseline, mix, similarity=True)
linked = customers(db, baseline, {"supplier-buyer": Pair("I1", "I2")}, identity="issuer")
```

Revenue adds industry loadings while keeping the baseline. Similarity uses
the selected mix as a unit vector. Its dot product with another issuer's
unit vector is cosine similarity. The peer block learns the covariance of
these directions. Select lines before the experiment. An incomplete or
empty vector gets no similarity loading. The raw variant uses observed
shares and flags missing inputs separately.

For named peers, predeclare supplier and customer issuer IDs, never ticker
labels. The feature must link both identities explicitly. A supplier loads
with its disclosed share, the customer with one. The engine updates the
shared variance and covariances from prior returns. The construction does
not estimate the economic effect of a disclosure. It assumes a common
shock with a fixed relative sensitivity and can count overlapping customers
more than once. Unmatched or ambiguous endpoints, zero or unknown shares,
unresolved customers and inactive links add no loading. The diagnostics
record the reason or the cited member ID. No future pair selection or
automatic inference from anonymized disclosures is performed.

## Calibrate joint return scenarios

Use a common set of simulated outcomes to estimate losses across several
portfolios. Reconcile those draws with the terminal losses observed on
individual names, groups and hedges. The first book defines the market
signal. Choose all calibration books before evaluating performance.

```python
import numpy as np
from stated.risk.calibration import portfolio_calibration

names = ("A", "B", "C")
books = [dict.fromkeys(names, 1/3), {"A": 1}, {"B": 1}, {"C": 1}, {"A": .5, "C": -.5}]
fit = portfolio_calibration(model.forecasts(), model.sessions, names, books, horizon=21)
# Each row is one supplied 21-session return scenario in names order.
adjusted = fit.apply(scenarios)
loss = -(adjusted @ np.array([.5, 0., -.5]))
var99 = np.quantile(loss, .99, method="inverted_cdf")
es99 = var99 + 100 * np.maximum(loss - var99, 0).mean()
both = ((adjusted[:, 0] < -.02) & (adjusted[:, 1] < -.02)).mean()
```

Use the same cutoff, horizon and fractional return convention for the sample
and the fit. Supply at least 100 draws, with many more for extreme tails.
If using arrays directly, `fit_calibration(returns, covariance, weights, horizon)`
takes close-by-security returns, covariance matrices in close order with
both horizons per close (1 then 21) and one row per book in security order.
Slice inputs through the forecast close. Each return ends at its row's close.

The dated API starts again after an uncovered name, missing return or
return unavailable at its own close. Both APIs require 126 warmup closes
and at least 504 completed windows, and retain up to 3,780 windows.
Use fixed books with nonzero projected variance and variation in both
the historical outcomes and the supplied draws.

Each book's scale responds to trailing squared surprises, signed market
moves and recent volatility relative to the forecast. A penalized Student
likelihood shares information across books, discounting overlapping labels
by the horizon. Filtered historical quantiles adjust scenario ranks. Beyond
the outer 1% or ten observations per side, whichever is larger, the target
keeps the original standardized tail spacings.

A single least-squares adjustment reconciles the targets. It gives less
weight to overlapping books and estimates sensitive to reweighting
63-session blocks. `fit.sensitivity` reports the approximate variability
of log scale from this calculation. It excludes uncertainty in the base
model and the tail sample. These are experimental estimates.

The output has zero sample mean. It preserves exact linear identities
across holdings. It can change variance, correlations, individual ranks
and discrete event sizes. Apply it to ordinary fixed-weight return sums
before imposing any explicit event assumptions. Reprice every book on
the same adjusted draws.

## Pending acquisitions

```python
from stated.risk.deals import deals
from stated.risk.structure import Pair
prices = {("2025-02-03", "S03"): (60, "2025-02-03T20:00:00Z")}
pending = deals(db, baseline, {"offer": Pair("I3", "I4")}, prices=prices, identity="issuer")
```

Predeclare buyer and target issuer IDs. Both cash per target share and buyer
shares per target share must be explicit. Use zero for a leg known to be
absent. A mixed offer needs a positive USD buyer price and its availability
before that close, keyed by trading date and buyer security. This example
supplies only one day. Other dates with mixed offers will have a gap.
The stock fraction is the value of the offered shares divided by total
consideration. The buyer loads with one and the target with that fraction
on the stock component when it is present. The target alone loads with
the cash fraction on a separate component. The peer block learns their
variances and covariances from eligible returns. Sparse deals depend heavily
on starting variances. The cash component can overlap with specific risk.

Only an eligible named proposal activates this overlay. Publicly available
revisions, termination and closing update it at the next eligible close.
Both horizons use the terms then known. No resolution date is inferred.
No consideration is imputed for missing legs, contingent payments, collars
or currencies other than USD. Restrict the experiment to fixed terms.
The model does not estimate completion odds or the probability of payment.

## Announced results

Define a date feature for the **next trading session affected by results**.
Record the session implied by a public announcement and the exchange's
calendar. Use the following session for an after-close release. Record
unknown when the timing is insufficient, and cite each revision. The
[simulation](examples/risk/ablations.py) imports dated notices from a table.

```python
from stated.risk.events import Results, schedules
scheduled = schedules(db, baseline, "next_results_session", calendar=days, identity="issuer")
direct = Results(scheduled, {})
with_peers = Results(scheduled, {"S01": ["S02"]}, prior_count=10)
```

Use the complete calendar known before the experiment, including the next
21 sessions. Restrict the panel to consecutive closes on it. Peer lists use
preselected **security** IDs. A schedule change takes effect only after its
public evidence. An elapsed date, unavailable notice, ambiguous issuer or
date outside the calendar adds no event. Diagnostics expose these gaps and
the remaining calendar length. Only the next event per issuer is modeled.

For each prior scheduled one-day event with a timely return, pool squared
return minus the preceding model variance. Shrink the mean toward zero with
ten zero observations by default and floor it at zero. Estimate spillover
from the excess return cross-product over the preceding covariance, pooled
and divided by reporting companies' squared returns for matched pairs.
Clip to ±1 and shrink toward zero by the same prior count. Each eligible
event adds one independent common shock over horizons containing its session.
The reporter loads with one and nominated peers with the estimated coefficient.
Open the results exposure in Risk for the dated schedule evidence.

These are scheduled windows, even when an announcement ultimately moves.
This estimate can double-count variance already absorbed by the base model.
It pools different companies and events and ignores differences in their
scale. Use it as an experimental comparison. No model predicts the results.

## Unnamed shared risk

```python
from stated.risk.residuals import unnamed
extended = unnamed(baseline, window=30)
```

For each completed interval, regress the timely returns on the preceding
close's loadings. Remove those fitted moves. Take the leading principal
direction of the trailing, time-centered residuals on securities with the
entire window observed. Scale it to unit root mean square and orient it to
agree with the previous direction on common securities. The forecast engine
estimates its variance alongside other factors. No loading is assigned until
the window is complete, when too few stocks qualify or when no distinct
direction exists. Missing exposures have diagnostics. Apply this before a
scheduled results overlay.

This is a shared movement with no economic label. Own risk is still the
diagonal variance left to each security. Successive directions may represent
different movements, especially when two principal components are close.
Sign alignment cannot make their economic meaning stable.

## Experimental joint losses from option quotes

Use this Python-only forecast for research. The regular portfolio report
keeps its calibrated marginal forecasts. The experiment changes both
marginal distributions and dependence. It has not established reliable
calibration of extreme monthly losses.

```python
from stated.risk.option_tails import Strip, option_risk

# Synthetic inputs for two Forecast objects at the same close.
front = Strip(daily.close, 6, .0012, .0010, .28)
back = Strip(daily.close, 21, .0041, .0034, .42)
model = option_risk(daily, monthly, 21, {"A": .6, "B": .4}, front, back)
q, es = model.loss({"A": .5, "B": .5}).tail(.99)
both = model.joint_probability({"A": 1.}, .10, {"B": 1.}, .10)
```

Supply a long-only benchmark proxy and forecasts in identical listing
order, without the covariance option overlay. This calculation materializes
both covariance matrices. Each strip takes the observation timestamp,
remaining trading sessions, total strip variance, total at-the-money
variance and optional skew. Use squared fractional returns to expiry.
Positive skew here means higher implied volatility for puts. Use the log
put/call IV ratio about one at-the-money standard deviation either side of
the forward. Use actual quote timestamps on the closing UTC date. The
near strip covers 3–10 sessions and the far strip 15–24. Optional
`stocks={listing: strip}` accepts 3–11 sessions. Without a far strip the
one-day model uses only the individual skew. Missing skews default to zero.

Project the covariance Σ onto the benchmark weights a with loading
b = Σa / √(a′Σa). Each state combines a market loss along b with residual
covariance Σ − bb′. A shared normal shock shifts the conditional market
loss and changes the variance of both components. Diagonal scaling of
the residual covariance retains hedge signs and peer structure. A
standardized multivariate t with seven degrees of freedom supplies the
remaining shocks. Integrate over 15 normal quadrature nodes. Compute
quantiles and ES from the whole mixture. Joint exceedance uses the
conditional t distribution in each state.

The benchmark variance signal is the geometric mean of the two implied
variance rates with a 15% discount. Shrink its ratio to native variance
halfway toward one in log space. The strip premium over at-the-money
variance informs uncertainty in log variance. The skew influences the
direction of the market shock. Individual updates subtract the implied
market adjustment interpolated to the stock tenor and attenuate the
remainder for partial horizon coverage. These are research assumptions.
[Schindelhauer and Zhou](https://www.dnb.nl/publicaties/publicaties-onderzoek/working-paper-2018/value-at-risk-prediction-using-option-implied-risk-measures/)
motivate testing option information. Their results do not establish these
coefficients or a universal mapping from option prices to probabilities.

For a 21-session forecast, pass `history=History(known, losses, residual,
multiplier)` from the same module to pool equally with historical shocks.
Supply at least 2,000 paired, completed windows. Divide each market loss
by its opening projected market standard deviation. Pair it with the mean
across names of summed squared daily market residuals divided by opening
projected residual variance. Use the common variance multiplier from
`monthly.variance_multipliers` at the current close. The caller must
construct these series point in time and timestamp the latest input.
The model centers market shocks and retains their within-bin variance
and associated residual energy in 20 bins with finer tails. Overlapping
observations share shocks. The [Bank of England study of filtered historical simulation](https://www.bankofengland.co.uk/-/media/boe/files/working-paper/2015/filtered-historical-simulation-value-at-risk-models-and-their-competitors.pdf)
gives background on scaling historical returns by forecast volatility.

For an alternative monthly research forecast, see [joint volatility paths
and learned option adjustments](risk-paths.md). It discounts the usual
level of index skew and estimates changes from completed outcomes.
