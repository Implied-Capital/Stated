# Replay a factor trial and two risk models

All 32 companies, short disclosures, security mappings and returns are invented.
From a checkout, use the [supported Python and SQLite versions](../../../README.md)
and choose a new output directory. The script refuses to reuse a folder.

```sh
python -m pip install '.[cli,risk]'
python docs/examples/risk/example.py simulated-market
stated --db simulated-market/research.sqlite ui --empty
```

After installation the replay runs offline, with no credentials, agent calls
or fees. It took about one second on a Mac with Python 3.13. The optional UI
command installs the usual local skills. Open **Factors** to see the 121 fits
or **Risk** to compare dates, inspect a revenue reading and reconcile the
next day's return. The last close has no subsequent return.

The script fixes seed 38 and a calendar of 122 weekdays starting January 1,
2025, including holidays. It treats the tables as simulated feeds. Individual
observations have their own availability times. A feature fixture supplies
two cited revenue shares per company. The first return has a known coefficient
of **0.013** on the Power share controlling for sector and size. Later returns
have random market, sector, size, Power and company shocks. Each fit uses 19
within-sector shuffles and both issuer splits. Independent rereading is unrun.

## Results on this fixture

After 40 return intervals, compare forecasts over the remaining 81 intervals.
The conventional model uses a market term, a sector indicator and standardized
size. The alternative replaces the indicator with both revenue shares. The
primary statistic is the average daily difference in [QLIKE](../../risk-statistics.md#paired-evaluation),
alternative minus conventional, with a Newey–West standard error. The two
fixed books are a spread and an equally weighted pair. Calibration and failure
counts are saved in the comparison's `summary.json`.

| Trading days | Family | Matched | Difference | Standard error |
| --- | --- | ---: | ---: | ---: |
| 1 | Securities | 2,592 | +0.011031 | 0.003339 |
| 1 | Books | 162 | +0.004917 | 0.003510 |
| 21 | Securities | 1,952 | +0.023844 | 0.022570 |
| 21 | Books | 122 | +0.005508 | 0.010533 |

The alternative lost on all four comparisons. Removing sector information
also removes a real source of variation in this simulation. This comparison
cannot isolate the effect of adding revenue shares while keeping sector.
The longer windows overlap heavily. These retrospective results check the
software and say nothing about forecast performance in actual markets.
