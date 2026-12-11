# Landing page

`index.html` is the Stated landing page: one static file with its styles, scripts and the logo inline. `logo.svg` is the same logo as a file: the mark beside "Stated" in Geist Medium, converted to outlines so it needs no font. Fonts load from Google Fonts. Open it in a browser to view it; there is no build step. `.github/workflows/pages.yml` publishes this folder to GitHub Pages whenever it changes on `main`.

`data/index.html` is the Data page, at `/data/`: the document sets we clean and maintain, built like the Features page. Each dataset is a card with its facts, one document before and after, and its particulars folded below (fetching one document, finding documents, downloading the whole set, the columns, coverage, parsing, limits); under it is what holds for every dataset: point-in-time use, how Stated's base layer is built from them, and the license. SEC filings as Markdown is the first dataset. Its example is the parser's real output for a table in Apple's 2024 annual report, beside the same rows as filed. The data sits in a public bucket, not in this repository. `filings/index.html` only forwards the page's earlier address, `/filings/`, to it.

`features/index.html` is the Features page, at `/features/`: the features we have already defined and run ourselves, ready to download, where the landing page is about defining your own. It closes by sending a reader whose feature is not there to the landing page. It is in two parts. The first holds a card for each published feature: its key and name, what it says, its facts (value, source documents, companies, history, updates), one real value with the passages it rests on, and its definition, own columns, coverage and limits folded below. The second is what holds for every feature: the files, the shared columns, one company's JSON, point-in-time use and the license. There is one feature so far, organic revenue growth; the next gets a card of its own, not a page. The example is a real row of the published set, Procter & Gamble's quarter ended September 30, 2026. The data sits in the same public bucket, under `features/<key>/`. All three pages link to the two as Data and Features.

The icons sit beside it. `favicon.svg` and `favicon.ico` (16, 32 and 48 px) use a cut of the mark for small sizes, with the gap between the blocks widened to whole pixels so it stays open; the SVG turns light when the browser is in dark mode. `apple-touch-icon.png` (180 px) uses the mark unchanged.

`task-design-lookahead-bias.pdf` is the paper "Describe, Don't Predict: Task Design as a Lever for Controlling Lookahead Bias" (December 2026), linked from the header of both pages and from the backtests section. `describe-dont-predict.pdf` is the earlier note "Describe, Don't Predict: LLM Agents as Point-in-Time State Builders" (Nov 4, 2026); no page links it now, and it stays at its address for links already shared.

`robots.txt` lets every crawler and agent read the whole site, and `sitemap.xml` names its three pages. The file is there so a fetcher that asks for it first gets a plain yes; without it the host answers that request with an error now and then, which a careful fetcher takes as a no.

The companies, filings and values in the page's examples are illustrative.

`search/index.html` is the Search page, at `/search/`: the open search API of the base layer's service. Its example is a real question asked of the service as of two dates, with one sentence from each passage shown; redo it from the service if the example is changed.

`factors/index.html` and `risk-model/index.html` are the Factors and Risk model pages. Both describe parts that are planned, written as they are meant to work; their cards are illustrations with invented figures.

`map.js` draws the home page's map from `map-data.json`: every company that has been in the index since 2016, with its sector, its months of membership, its revenue by year and the day each annual and quarterly report became public. `map_data.py` builds that file from the filings dataset and the SEC's own records; nothing in it is invented or read by a model. Run it again to bring the map up to date.
