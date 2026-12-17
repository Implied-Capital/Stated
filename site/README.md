# Landing page

Open `index.html` directly or run `python -m http.server --directory site` from the repository root. The homepage uses `home.css`, `home.js` and the outlined wordmark in `logo.svg`. Geist and Geist Mono load from Google Fonts. The hero panel is drawn locally on a canvas. There is no build step. `.github/workflows/pages.yml` publishes this folder to GitHub Pages whenever it changes on `main`.

The homepage shows six readings from the [customer destocking study](../docs/examples/inventory/experiment.md). The typed question matches [the study definition](../docs/examples/inventory/destocking.json). The hero panel is the same run's `panel.csv` export: the 64 companies with at least one `yes`, in alphabetical order, across the 20 quarter-end cutoffs from 2021 through 2025, under their 2020 names without legal suffixes. A blue cell is a `yes`, a faint cell is a filing with none found (`other` or no screened passage) and a gap is a blank (no filing, or the reader was unsure). Pointing at a cell shows its company, cutoff and value above the panel; `none found` means the study's screen sent no passage to the reader. The export is not in the repository, so `panel` in `home.js` must be regenerated if the study is rerun. Step 2 and the Python snippet describe a run of the same question over every company in the filing catalog from 2016 through 2025, which the public Feature API starts with `universe="catalog"` and no other input; that run has not been made, and the readings shown are from the study. The study used generated instructions and a custom passage screen, so the snippet can produce different readings. The site itself runs no model calls. The homepage's header and footer link only to the docs, the repository and the lookahead paper.

The icons sit beside it. `favicon.svg` and `favicon.ico` (16, 32 and 48 px) use a cut of the mark for small sizes, with the gap between the blocks widened to whole pixels so it stays open; the SVG turns light when the browser is in dark mode. `apple-touch-icon.png` (180 px) uses the mark unchanged.

The homepage footer links to `task-design-lookahead-bias.pdf`. Keep `describe-dont-predict.pdf` for previously shared links.

`robots.txt` links to `sitemap.xml`, which lists only the homepage.

`data/`, `filings/` and `features/` hold no pages. Each forwards its earlier address to the guide that replaced it, [the SEC filings dataset](../docs/filings-dataset.md) or [published features](../docs/published-features.md), because the published data and the 0.1.0 package cite those addresses for attribution.
