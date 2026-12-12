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
