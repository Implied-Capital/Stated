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

## Local map files

The same command writes `display.json` and a new `risk-map/` directory.
The [generator](../../../stated/risk/map.py) converts three saved one-day
forecasts into the website's file format. It writes a company index, a
snapshot per date and 16 shards of simulated sales disclosures. To repeat
the export from the checkout into another new directory, run

```python
import json
from pathlib import Path
from stated.risk.map import generate

root = Path("simulated-market")
report, = (root / "research.sqlite.risk").iterdir()
generate(report, json.loads((root / "display.json").read_bytes()), root / "second-map")
```

Company metadata uses stable listing IDs and a fixed capitalization in
billions known by the first close. Supply the first eligible date for each
sales report, whole percentages and a distributable excerpt. Only include
facts and names cleared for the entire intended audience. Shards are public
to anyone who can read the directory, including entries for later dates.

Coordinates are the two leading axes of centered forecast correlation,
scaled separately for each date. Direction can change. Volatility uses 252
sessions per year. Own share divides specific by total variance. Each link
sums positive within-group covariance divided by the pair's forecast
volatilities, excluding market and cross-group terms. Its five slots are
industry, style, mix, deal and other. Ranking keeps the strongest eight at
either endpoint. These descriptive strengths can differ from correlation.
This example contains no deals. The website's 31 historical snapshots use
a different stored model run with inputs outside this checkout.

## Keep sector and add one component

Run `python docs/examples/risk/ablations.py simulated-components` to save
separate comparisons with the same seed, windows and books. Each cell is the
change in QLIKE with its standard error in parentheses.

| Added component | 1-day securities | 1-day books | 21-day securities | 21-day books |
| --- | ---: | ---: | ---: | ---: |
| Revenue shares | −0.003370 (0.001718) | −0.004727 (0.002376) | −0.000078 (0.004817) | −0.008483 (0.002508) |
| Cosine similarity | −0.006757 (0.002017) | −0.004427 (0.002613) | −0.003372 (0.004775) | −0.008492 (0.002794) |

Both additions reduced loss on this fixture. The 21-day security differences
were smaller than their standard errors. The simulation uses the power share
to generate returns, so a benefit from this signal is unsurprising. These
multiple comparisons share the same data and were run after inspecting the
replacement experiment. The conventional model remains the default.

The script also adds two simulated links separately. Issuer 2 accounts for
40% of Issuer 1's sales. Issuer 3 proposes to buy Issuer 4 on session 21,
with $30 cash and half a share at a fixed simulated quote of $60. It
withdraws the bid on session 101. Neither story changes the simulated return
process. This is a check on adding irrelevant information.

| Added component | 1-day securities | 1-day books | 21-day securities | 21-day books |
| --- | ---: | ---: | ---: | ---: |
| Customer | +0.000157 (0.000189) | −0.000698 (0.000722) | +0.000985 (0.000151) | −0.000648 (0.001901) |
| Deal | +0.000403 (0.000181) | +0.003721 (0.002132) | +0.000922 (0.000149) | +0.009744 (0.003116) |

The customer component was mixed and the deal component lost across all
four comparisons. Neither is enabled by default.

Issuer 1 also announces simulated results four sessions in advance every ten
sessions. Adding a schedule alone or with a nominated peer gave mixed results.

| Added component | 1-day securities | 1-day books | 21-day securities | 21-day books |
| --- | ---: | ---: | ---: | ---: |
| Scheduled results | +0.000091 (0.000111) | +0.002624 (0.001084) | −0.000084 (0.000083) | −0.000746 (0.000645) |
| Results with peers | +0.000098 (0.000114) | +0.001844 (0.000759) | −0.000082 (0.000082) | −0.000511 (0.000437) |

Both increased one-day loss. The 21-day changes were small compared with
their uncertainty. These comparisons use the same conventional baseline.

Adding one unnamed residual component with a 30-session window changed
one-day loss by −0.000277 (0.002247) for securities and −0.003175 (0.003630)
for the books. The corresponding 21-day changes were −0.000705 (0.004038)
and −0.001766 (0.009693). All four estimates are smaller in magnitude than
their standard errors.
