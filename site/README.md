# Landing page

`index.html` is the Stated landing page: one static file with its styles, scripts and the logo inline. `logo.svg` is the same logo as a file: the mark beside "Stated" in Geist Medium, converted to outlines so it needs no font. Fonts load from Google Fonts. Open it in a browser to view it; there is no build step. `.github/workflows/pages.yml` publishes this folder to GitHub Pages whenever it changes on `main`.

`data/index.html` is the Data page, at `/data/`: the document sets we clean and maintain, built like the Features page. Each dataset is a card with its facts, one document before and after, and its particulars folded below (fetching one document, finding documents, downloading the whole set, the columns, coverage, parsing, limits); under it is what holds for every dataset: point-in-time use, how Stated's base layer is built from them, and the license. SEC filings as Markdown is the first dataset. Its example is the parser's real output for a table in Apple's 2024 annual report, beside the same rows as filed. The data sits in a public bucket, not in this repository. `filings/index.html` only forwards the page's earlier address, `/filings/`, to it.

`features/index.html` is the Features page, at `/features/`: the features we have already defined and run ourselves, ready to download, where the landing page is about defining your own. It closes by sending a reader whose feature is not there to the landing page. It is in two parts. The first holds a card for each published feature: its key and name, what it says, its facts (value, source documents, companies, history, updates), one real value with the passages it rests on, and its definition, own columns, coverage and limits folded below. The second is what holds for every feature: the files, the shared columns, one company's JSON, point-in-time use and the license. There are two features so far, organic revenue growth and business mix; the next gets a card of its own, not a page. Each card's example is a real row of the published set: Procter & Gamble's quarter ended September 30, 2026, and Walt Disney's fiscal year ended September 27, 2025. The data sits in the same public bucket, under `features/<key>/`. All three pages link to the two as Data and Features.

The icons sit beside it. `favicon.svg` and `favicon.ico` (16, 32 and 48 px) use a cut of the mark for small sizes, with the gap between the blocks widened to whole pixels so it stays open; the SVG turns light when the browser is in dark mode. `apple-touch-icon.png` (180 px) uses the mark unchanged.

The homepage links `task-design-lookahead-bias.pdf` from the section on backtests. Keep `describe-dont-predict.pdf` for previously shared links.

`robots.txt` links to `sitemap.xml`. The sitemap lists the homepage and the five sections Data, Search, Features, Factors and Risk model. The last two are previews.

The Skyworks card links the product description and customer concentration to the November 2025 annual filing. The October 2025 announcement supplies the deal terms and the June 2026 filing supplies its last cited status. The stored 75/25 allocation and the published single-line classification are estimates. Use `stated demo` to check the customer and deal offline. The other homepage cards and the guidance slider are illustrative.

`search/index.html` is the Search page, at `/search/`: the open search API of the base layer's service. Its example is a real question asked of the service as of two dates, with one sentence from each passage shown; redo it from the service if the example is changed.

The Factors and Risk pages describe previews. The cards use invented figures. The risk map on the home and Risk pages shows a stored run with 31 dates from July 1, 2019 through November 27, 2026. The original market inputs and model state are outside this checkout. The existing snapshots are preserved for inspection. None of those 31 forecasts can be reproduced from the public code alone.

### Build a separate example

The [offline example](../docs/examples/risk/) creates a new comparison and a small map from entirely invented data. From a fresh checkout with the supported Python and SQLite versions, run

```sh
python -m pip install '.[risk]'
python docs/examples/risk/example.py simulated-market
python site/risk_map.py simulated-market/research.sqlite.risk/* simulated-market/display.json local-map
diff -r simulated-market/risk-map local-map
```

The last command should give no output. Both exports use the same generator in Stated. No external ledger or agent is required. Choose a fresh directory outside the website. Keep private reports, source material and generated files out of version control.

The browser reads `index.json` for dates and company labels. A date file holds nodes with company index, two positions in thousandths, capitalization in billions, annual volatility in thousandths and own variance share in hundredths. Links use local node indices, then five contributions and overlap in hundredths, then a shared line count. A deal names two node indices, buyer, target and excerpt. Each of 16 `mix-NN.json` shards uses company index modulo 16 and groups dated lines with whole percentages and excerpts. The [example notes](../docs/examples/risk/#local-map-files) describe how the new model computes these fields.
