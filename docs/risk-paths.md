# Experimental monthly portfolio paths

This Python research forecast estimates a joint loss distribution over 21
trading sessions. It takes caller-supplied histories, option summaries and
native Stated forecasts. The Risk view and `portfolio_risk` keep their
existing forecasts. Install the risk extra.

## Translating option quotes

Create one filter per index, then call it once at every trading close in
order. A missing return must still have a row. Use a stable listing ID
throughout. Supply fractional returns ending at the close, using only
observations available by that time. Use `None` for a missing index
return. Omit missing stocks from the day's return mapping. Today's
variance forecasts cover future sessions only.

```python
from stated.risk.option_filter import OptionFilter, Quote
from stated.risk.option_tails import Strip

calibration = OptionFilter()
# One synthetic close. In a replay, keep the filter between closes.
close = "2020-01-02T21:00:00Z"
seen = "2020-01-02T15:35:00Z"
front = Quote(Strip(seen, 6, .0007, .0006, .2), spread=.08)
back = Quote(Strip(seen, 21, .0025, .0022, .4), spread=.06)
adjustment = calibration.update(
    close, -.008, .0021, front=front, back=back,
    stocks={"A": Quote(Strip(seen, 7, .0036, .0032), spread=.12)},
    returns={"A": -.014}, daily={"A": .0004}, monthly={"A": .009},
)
```

The third argument is the projected physical index variance over 21
sessions, including the common variance multiplier used in the path
forecast. The single-name inputs are the unadjusted daily and monthly
variances. Use the same [strip units and tenor ranges](risk-statistics.md#experimental-joint-losses-from-option-quotes)
as the earlier joint forecast. Supply the bid/ask width of the variance
strip divided by its midpoint. Set `wings=False` when skew is missing.
Omit both index strips when either tenor is unavailable. The filter
can still learn from completed past readings.

The index variance adjustment minimizes regularized QLIKE using realized
variation over the next 21 closes. Predictors are implied variance relative
to projected variance, the near/far slope, projected variance level and
strip premium over at-the-money variance. It starts with equal log weights
on physical and implied variance. Each completed window receives at most
1/21 weight because adjacent labels overlap. A 25% width halves the quote
weight. The market variance multiplier is bounded between 0.5 and 2.

### Why discount skew?

[Research on index option skew](https://people.umass.edu/nkapadia/docs/Bakshi_Kapadia_Madan_2003_RFS.pdf)
and the [skewness risk premium](https://orbilu.uni.lu/bitstream/10993/18515/1/Skewness%20Risk%20Premium_Theory%20and%20Empirical%20Evidence_Lehnert_Lin_Wolff_March%202014%20%282%29.pdf)
motivates separating the usual cost of downside insurance from changes
in physical risk. A positive log put/call IV spread means richer puts.
Only a departure from the historical, reliability-weighted level of this
spread produces an additional tilt. The market's historical asymmetry
already enters the paths.

The regression target is downside minus upside squared daily returns
divided by total realized variation. This bounded proxy captures realized
asymmetry. It differs from the third moment of cumulative returns. Fit
the slope jointly with controls for the variance predictors. Shrink it
toward 0.15, restrict it to [0, 0.5], then discount the contribution of
the current surprise for spread and effective history. At 12 equivalent
months of history the latter discount is one half. The final log scale
tilt has magnitude at most 0.10. It is zero without usable historical
and current wings. Both slope and tilt are visible on the adjustment.
These numerical choices are research priors.

For each quoted stock use completed realized-to-implied variance ratios
over the nearest whole number of sessions. Shrink individual estimates
toward the pooled stock reading using 26 equivalent observations, limit
the update to the fraction of the month covered and discount wide quotes.
The filter requires all returns in each window. Close-to-close variation
only approximates the option's intraday observation-to-expiry interval.

## Projecting a month of joint losses

Fit one library on **completed** daily histories. Supply an aligned market
loss vector (positive on down days), a matrix of industry returns and a
matrix of style returns. Give the timestamp when the last input was
available. Use at least 3,000 rows, ideally multiple market cycles. The
caller handles missing observations, release times and survivorship.
Keep the library fixed for an evaluation period.

```python
from stated.risk.volatility_paths import PathLibrary
from stated.risk.path_risk import path_risk
from stated.risk.monthly import variance_multipliers

paths = PathLibrary.fit(known, market_losses, industries, styles)
common, residual = variance_multipliers(broad_losses, broad_variances)
risk = path_risk(
    monthly_forecast, {"basket": {"A": .5, "B": .5}, "other": {"C": 1.}},
    benchmark, paths, common=common[-1], residual=residual[-1],
    adjustment=adjustment,
)
q, es = risk.loss("basket").tail(.99)
p = risk.joint_probability("basket", .10, "other", .10)
```

Use a native 21-session forecast without the covariance options overlay.
The long-only benchmark is a mapping from listing IDs to weights summing
to one. Use broad daily losses and corresponding opening 21-session
variance forecasts through the current close for the [physical variance
multipliers](risk-statistics.md#how-the-21-day-forecast-handles-changing-volatility).
The adjustment from the option filter must match that close. Omit it for
a returns-only forecast. Both books and benchmark use the current roster.
All loss thresholds and outputs are fractions of capital.

### Path construction

1. Filter the market with asymmetric GARCH. Project industry and style
   series off the market, then estimate a separate symmetric variance
   recursion for each group's average standardized residual energy.
   Fit the three filters 64 times with shared random weights on 252-day
   blocks. Stratify each block's weights across draws to reduce sampling
   error in the contribution of rare shocks. This Bayesian bootstrap
   propagates uncertainty in the shock samples and volatility
   coefficients. It leaves the factor exposures,
   option regression coefficients and functional forms fixed within a
   forecast.
2. Replay consecutive 21-day blocks of the filtered innovations in each
   draw. Start each path at unit variance and update each day's variance
   from the preceding simulated shock. A large market loss can raise
   volatility abruptly and keep it high through the remaining sessions.
   Historical blocks preserve the timing of shocks across groups. This is
   a [filtered historical simulation](https://www.bankofengland.co.uk/-/media/boe/files/working-paper/2015/filtered-historical-simulation-value-at-risk-models-and-their-competitors.pdf)
   with today's variance level supplied separately.
3. Pool the paths. Preserve market mean and variance and the two residual
   energy levels in 40 groups, dividing each loss bin into two by relative
   industry and style intensity. Apply the option tilt to positive and
   negative market groups in opposite directions, recenter and restore
   unit market variance. Scale the result by today's projected variance.
4. Project the benchmark out of each signed book. Apply individual
   adjustments to the remaining exposures and remove any induced
   benchmark exposure. Split factor innovations with the symmetric square
   root of the factor covariance. Keep peer covariance blocks intact.
   The industry bucket includes remaining market factor exposure and
   other named factors outside style and peer blocks. Unnamed factors
   join the peer bucket. Without separate historical peer and security
   panels, peer energy uses normalized geometric mean dispersion and
   independent risk uses an equal blend of peer energy and one.
5. Use a conditional multivariate t with seven degrees of freedom in
   each group. Integrate the resulting mixture for probabilities,
   quantiles and expected shortfall. The loss distribution is a smoothed
   approximation to the paths. It cannot estimate the frequency of
   completely novel shocks from the historical replay. The same states
   drive all portfolios, so [dependence can vary in stress](https://www.ecb.europa.eu/pub/pdf/scpwps/ecbwp204.pdf).
   The model does not require every pair's correlation to increase.

With unit multipliers and no option adjustment, the law reproduces the
input portfolio covariance, including hedge signs and peer effects.
The number of overlapping paths measures computational coverage. It
does not count independent observations of the tail.

## Keeping each portfolio's calibrated loss distribution

Use `joint_portfolio_risk` when each book should keep its existing
[portfolio forecast](risk-statistics.md#portfolio-losses) and only the
dependence between books should come from paths. This experimental Python
function reports the last close in the supplied history. The Risk view
and ordinary portfolio estimates are unchanged.

```python
from stated.risk.path_risk import joint_portfolio_risk

books = {"first": {"A": .5, "B": .5}, "second": {"C": 1.}}
joint = joint_portfolio_risk(
    forecasts, sessions, books, benchmark, paths, adjustment=adjustment,
)
var, es = joint.loss("first").tail(.99)
both_lose_ten_percent = joint.joint_probability("first", .10, "second", .10)
both_exceed_own_var = joint.joint_breach_probability("first", "second", .99)
```

Supply both native horizons in order for each session, through the
forecast close. The function consumes the forecast stream once. Provide
a benchmark and library as above. Omit the adjustment when option quotes
are unavailable. The latest adjustment affects dependence only. Each
portfolio must have complete coverage at the last close. During warm-up
the marginal forecast retains its usual prior and fitted status. The
path calculation uses unit multipliers until the asymmetric volatility
prior is available.

For a 10% loss, first compute the probability of exceeding 10% under
each portfolio's own distribution. Find the loss threshold in each
simulated distribution with that same exceedance probability. Evaluate
the path model's joint probability at those two thresholds. For both
books exceeding their own 99% VaR, the two probabilities are simply 1%.
This [copula construction](https://qed.econ.queensu.ca/faculty/mackinnon/econ872/papers/patton-2002.pdf)
keeps the ranks of simulated losses and the marginal distributions
from `portfolio_risk`. Conditional correlations can change with stress.
The final linear correlation can differ from the original simulation's.

Interpret these probabilities as simultaneous events for the specified
books. Transforming each portfolio separately need not preserve the
arithmetic of combined positions. To get VaR for a combined portfolio,
supply its net weights as another book. Compare joint forecasts against
a simpler dependence model with identical marginal probabilities before
relying on the extra complexity.
