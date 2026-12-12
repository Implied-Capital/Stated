# Risk statistics preview

Install the optional NumPy routines from a checkout with `python -m pip install '.[risk]'`. They operate on supplied arrays. No data feed, graph, agent, separate repository or hosted service is required. The conventional model below uses supplied numerical exposures. Map-based forecasts still need evaluation.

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

## Conventional covariance preview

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
ordering, settings and diagnostics. Compute covariance as
`X @ F @ X.T + diag(d)` with exposures X, factor covariance F and
specific variances d, in squared fractional return units. Both components
must be finite. The factor covariance must be symmetric and positive
semidefinite to absolute tolerance 1e-12. The specific variances must be
nonnegative.

Default factor variances use 40- and 500-update half-lives. Specific
variances use 60 and 500. Correlations use 250 with 20% shrinkage toward
block averages and a 0.05 eigenvalue floor before renormalization. The
posterior update accounts for variance absorbed by fitted factors.
With fewer than 20 known peers, a new security starts at 2% daily
volatility. Otherwise it starts from the median variance among known
members. Log variances revert toward their long-run levels over the
forecast path. These are initial settings for evaluation.
