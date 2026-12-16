# Landing page

`index.html` is the Stated landing page: one static file with its styles, scripts and the logo inline. `logo.svg` is the same logo as a file: the mark beside "Stated" in Geist Medium, converted to outlines so it needs no font. Fonts load from Google Fonts. Open it in a browser to view it; there is no build step. `.github/workflows/pages.yml` publishes this folder to GitHub Pages whenever it changes on `main`.

The first example uses [numeric guidance summaries](../stated/samples/guidance.csv) and links to five of the eight earnings calls. Use `stated examples transcripts` to check the widths. Only explicitly adjusted or non-GAAP EPS qualifies. The package and site omit the original transcript text.

The sales example uses FY2023 and FY2024 reports from the five companies with destination-based disclosures in [the geographic sample](../stated/samples/geography.json). The amounts on the page are in USD millions. If the data changes, check every selector option against `stated examples` and the linked filings. The signed bars share a scale of ±25 percentage points.

`data/index.html` is the Data page, at `/data/`: a runnable offline example for a user’s own text followed by the document sets we clean and maintain. Each dataset is a card with its facts, one document before and after, and its particulars folded below (fetching one document, finding documents, downloading the whole set, the columns, coverage, parsing, limits); under it is what holds for every dataset: point-in-time use, how Stated's base layer is built from them, and the license. SEC filings as Markdown is the first dataset. Its example is the parser's real output for a table in Apple's 2024 annual report, beside the same rows as filed. The data sits in a public bucket, not in this repository. `filings/index.html` only forwards the page's earlier address, `/filings/`, to it.

`features/index.html` is the Features page, at `/features/`: the features we have already defined and run ourselves, ready to download, where the landing page is about defining your own. It closes by sending a reader whose feature is not there to the landing page. It is in two parts. The first holds a card for each published feature: its key and name, what it says, its facts (value, source documents, companies, history, updates), one real value with the passages it rests on, and its definition, own columns, coverage and limits folded below. The second is what holds for every feature: the files, the shared columns, one company's JSON, point-in-time use and the license. There are two features so far, organic revenue growth and business mix; the next gets a card of its own, not a page. Each card's example is a real row of the published set: Procter & Gamble's quarter ended September 30, 2026, and Walt Disney's fiscal year ended September 27, 2025. The data sits in the same public bucket, under `features/<key>/`. All three pages link to the two as Data and Features.

The icons sit beside it. `favicon.svg` and `favicon.ico` (16, 32 and 48 px) use a cut of the mark for small sizes, with the gap between the blocks widened to whole pixels so it stays open; the SVG turns light when the browser is in dark mode. `apple-touch-icon.png` (180 px) uses the mark unchanged.

The homepage links `task-design-lookahead-bias.pdf` from the section on backtests. Keep `describe-dont-predict.pdf` for previously shared links.

`robots.txt` links to `sitemap.xml`. The sitemap lists the homepage and the five sections Data, Search, Features, Factors and Risk model.

The Skyworks card links the product description and customer concentration to the November 2025 annual filing. The October 2025 announcement supplies the deal terms and the June 2026 filing supplies its last cited status. The stored 75/25 allocation and the published single-line classification are estimates. Use `stated demo` to check the customer and deal offline. The Features tab shows the quarter-end values from the [Apple share example](../README.md#extract-your-own-feature). The Data and Search tabs and the guidance slider are illustrative.

`search/index.html` is the Search page, at `/search/`: the open search API of the base layer's service. Its example is a real question asked of the service as of two dates, with one sentence from each passage shown; redo it from the service if the example is changed.

The Factors and Risk pages describe the local tools. The Factors page and the Factors tab on the homepage use the FY2024 China shares from the geographic sample with [simulated returns](../stated/samples/simulated_returns.csv). Check both against `stated examples factors`. The card on the homepage that splits one stock's return uses invented figures. The risk map on the home and Risk pages shows a stored run with 31 dates from July 1, 2019 through November 27, 2026. The original market inputs and model state are outside this checkout. The existing snapshots are preserved for inspection. None of those 31 forecasts can be reproduced from the public code alone.

On the Risk model page, four more examples come from the same stored run as the map. The portfolio example comes from a separate study.

- **The example days** in the card at the top: one stock's return on one day in six pieces that add up to it, the size the forecast expected of each piece, and how the stock's forecast variance divided the evening before. There are five, each chosen to show a different thing: JPMorgan Chase on April 9, 2025 (the market), U.S. Bancorp on March 13, 2023 (the industry), Tesla on October 24, 2024 (its own results), Dollar Tree on June 1, 2023 (a peer's results) and Discover on January 22, 2025 (a pending deal). A caption names another company only where the run records the fact.
- **Calibration**, under "How the forecast is scored": realized over forecast variance for each piece and for the whole return, and how often a stock's own piece fell beyond two standard deviations, from January 3, 2023 through November 30, 2026. Those are the years after the ones the run's settings were chosen on. All seven ratios are shown, including the two furthest from one.
- **How a company's risk divides**, in the map's panel when a company is selected, on both pages that carry the map: its variance forecast for the next trading day, divided between the market, industry, style, statistical factors, and what is left to the company and its peers.
- **A company day by day**, in the strip under the map when a company is selected, on both pages that carry the map: its daily returns in the year to the map's date against the band of two standard deviations the forecast fixed each evening before, the days it was due to report results, the share of days that fell outside the band, and its five largest own moves of that year.

### Portfolio VaR and expected shortfall

The [portfolio example](risk-model/index.html#portfolio) uses the March 7, 2025 close from the US stock study in section 20 of the [risk model paper](../docs/risk-model-spec-v3.pdf). It holds the ten stocks ranked 61–70 by market capitalization on May 1, 2018 at fixed weights of 10% each. This run omitted revenue mix, earnings dates, option prices and acquisition terms. The example was selected because it was the study’s only 21-day breach of 99% VaR on long-only portfolios.

The page embeds the two forecasts and a single series of cumulative additive returns, rounded to basis points. Both horizons start at zero and use the same March 10 close. The 21-day series ends on April 7 at −16.76%. The chart plots the 99% VaR threshold in return space (−15.93%), while the forecast table reports VaR and ES as positive losses. The probability column is in basis points of probability. The portfolio data are independent of the map export.

### The figures from the stored run

`risk_ledger.py` writes all four, and its docstring says what each file holds. The risk model that made the run is private and is not part of this repository. The script imports that model's own reader when it runs, so it needs a checkout of the model and that checkout's Python:

```sh
RISK_MODEL/.venv/bin/python site/risk_ledger.py RISK_MODEL
```

It writes `risk-model/ledger.json` (the example days and the check of sizes), one `risk-map/risk-DATE.json` beside each date of the map, and `risk-map/days.json` with one `risk-map/days/N.json` for each company. It first checks that the site's map has the same dates and companies as the run, that each day's six pieces add up to the stock's return, and that what a caption says of another company is what the run records. To change an example day, edit `DAYS` in the script and run it again. What is published of each stock and day is its return and the forecast's size for the whole return, as one standard deviation. The six pieces are published only for the days in `DAYS`, and the own piece for each company's largest own moves. The day-by-day files come to about 16 MB and a new export rewrites every one of them, so run it again only when the stored run changes.

Three choices are built into the shares, and the page states them. The bar divides a one-day forecast, so when a company reports results on that day the jump expected on them is counted in the last share, and the panel says how large it is. A share can be below zero, because a part's share is its covariance with the whole return; it is drawn hatched, to the left of zero. And the last share is "peers and own" together, since the forecast holds a company's specific risk whole before the day. That is why the panel no longer shows the map's own figure for the share of risk specific to a company beside it: the two are different quantities, and a map without the shares still shows the map's figure.

### Build a separate example

The [offline example](../docs/examples/risk/) creates a new comparison and a small map from entirely invented data. From a fresh checkout with the supported Python and SQLite versions, run

```sh
python -m pip install '.[risk]'
python docs/examples/risk/example.py simulated-market
python site/risk_map.py simulated-market/research.sqlite.risk/* simulated-market/display.json local-map
diff -r simulated-market/risk-map local-map
```

The last command should give no output. Both exports use the same generator in Stated. No external ledger or agent is required. Choose a fresh directory outside the website. Keep private reports, source material and generated files out of version control.

The browser reads `index.json` for dates and company labels. A date file holds nodes with company index, two positions in thousandths, capitalization in billions, annual volatility in thousandths and own variance share in hundredths. Links use local node indices, then five contributions and overlap in hundredths, then a shared line count. A deal names two node indices, buyer, target and excerpt. Each of 16 `mix-NN.json` shards uses company index modulo 16 and groups dated lines with whole percentages and excerpts. An optional `risk-DATE.json` beside a date file names the trading day its forecast is for and holds, for each node in the date file's order, five whole percentages that add up to 100 (market, industry, style, statistical, peers and own), with the jump expected on results as a sixth when the company reports that day. `days.json` lists the run's trading days, how many of them the strip under the map shows and how many moves it lists. `days/N.json`, where N is the company's index, holds `runs` (each a first day's index, then the returns and the forecast sizes of the days that follow it without a gap, in hundredths of a percent), `release` (the days the company was due to report results), `out` (the days whose return fell outside two standard deviations) and `moves` (day, return, own piece and the size forecast for the own piece, for the largest own moves in the year to each map date). The browser loads one company's file when that company is selected. The local exporter writes none of these three kinds of file, and a map without them shows the panel and no strip. The [example notes](../docs/examples/risk/#local-map-files) describe how the new model computes these fields.
