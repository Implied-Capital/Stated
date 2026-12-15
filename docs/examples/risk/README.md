# Replay a factor trial and two risk models

To run the [full model](../../risk-statistics.md#run-the-full-model) with
all optional inputs, install the risk extra and run
`python docs/examples/risk/main.py`. The [script](main.py) simulates 145
closes and 62 listings. It requires no network or external data.

## Compare two sets of exposures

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
command installs the usual local skills. Open **Other views** → **Factors** to see the 121 fits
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
| 1 | Securities | 2,592 | −0.017730 | 0.008989 |
| 1 | Books | 162 | +0.012721 | 0.014558 |
| 21 | Securities | 1,952 | −0.009117 | 0.034272 |
| 21 | Books | 122 | −0.004521 | 0.018130 |

With the tuned settings, the alternative scored better on three of four
comparisons. Substituting revenue shares also removes sector information.
This comparison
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
| Revenue shares | −0.024730 (0.006696) | −0.016280 (0.007806) | −0.029572 (0.004475) | −0.028227 (0.012741) |
| Cosine similarity | −0.024859 (0.006914) | −0.003670 (0.005535) | −0.026656 (0.008609) | −0.013510 (0.008685) |

Both additions reduced loss on this fixture. The simulation uses the power share
to generate returns, so a benefit from this signal is unsurprising. These
multiple comparisons share the same data and were run after inspecting the
replacement experiment.

The script also adds two simulated links separately. Issuer 2 accounts for
40% of Issuer 1's sales. Issuer 3 proposes to buy Issuer 4 on session 21,
with $30 cash and half a share at a fixed simulated quote of $60. It
withdraws the bid on session 101. Neither story changes the simulated return
process. This is a check on adding irrelevant information.

| Added component | 1-day securities | 1-day books | 21-day securities | 21-day books |
| --- | ---: | ---: | ---: | ---: |
| Customer | +0.000043 (0.000344) | +0.000970 (0.000459) | +0.000126 (0.000242) | +0.000842 (0.000816) |
| Deal | +0.000108 (0.000248) | +0.001928 (0.001199) | +0.000719 (0.000225) | +0.003812 (0.002295) |

Both components increased loss in all four comparisons. Neither is enabled by default.

Issuer 1 also announces simulated results four sessions in advance every ten
sessions. Adding a schedule alone or with a nominated peer gave mixed results.

| Added component | 1-day securities | 1-day books | 21-day securities | 21-day books |
| --- | ---: | ---: | ---: | ---: |
| Scheduled results | +0.000090 (0.000155) | +0.003881 (0.001629) | −0.000092 (0.000096) | −0.001436 (0.001148) |
| Results with peers | +0.000097 (0.000159) | +0.002909 (0.001220) | −0.000091 (0.000096) | −0.001028 (0.000814) |

Both increased one-day loss. The 21-day changes were small compared with
their uncertainty. These comparisons use the same conventional baseline.

Adding one unnamed residual component with a 30-session window changed
one-day loss by −0.008524 (0.003373) for securities and −0.001096 (0.005011)
for the books. The corresponding 21-day changes were −0.004871 (0.002595)
and −0.004493 (0.004627).
