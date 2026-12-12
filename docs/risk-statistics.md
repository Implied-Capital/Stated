# Risk statistics preview

Install the optional NumPy routines from a checkout with `python -m pip install '.[risk]'`. They operate on supplied arrays. No data feed, graph, agent, separate repository or hosted service is required. Stated does not yet produce day-ahead or monthly forecasts from the map.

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
