# Changelog

## [0.1.2](https://pypi.org/project/stated-ai/0.1.2/) (2026-12-17)

- A request to the service that cannot connect, times out or finds the service busy is now tried again three times, with a longer wait each time, before it fails. Before, one dropped connection failed the reading.

## [0.1.1](https://pypi.org/project/stated-ai/0.1.1/) (2026-12-17)

- Lowered the required SQLite from 3.51.3 to 3.45, so Stated runs on the python.org installers and on Ubuntu 24.04's Python. Before, the first database call failed there. A Python built against the SQLite in macOS, as pyenv builds are, is still refused, now with a message that says why.
- A run now starts by printing how many cutoffs are pending and about how many documents it will read, and its progress lines give a rough time left.
- Moved the [SEC filings dataset](docs/filings-dataset.md) and [published features](docs/published-features.md) guides from the website into the repository. The website is now the homepage alone.

## [0.1.0](https://pypi.org/project/stated-ai/0.1.0/) (2026-12-16)

- Renamed the Python distribution to `stated-ai`. Python imports and the `stated` command stay the same. Use a fresh environment if you installed an earlier build under the name `stated`.

- Added local document imports, keyword search and cited features on your own text. Try the [earnings call example](docs/examples/transcripts.md) with `stated examples transcripts`.
- Added Python previews, estimates, resumable feature runs and a local evidence viewer. Read individual values or tables with citations for each cell.
- Added period-aligned arithmetic over saved readings and local data, including year-over-year growth, concentration, reconciled revenue drivers, geographic contributions and business-mix comparisons.
- Added in-memory alignment and factor estimates for user-supplied returns. The installed [offline examples](docs/examples/README.md) include SEC figures and a separate demonstration with simulated returns.

- Changed the risk schedule's defaults after a test-period comparison: it reads dates from prior results and company websites when supplied, and no longer adjusts for the absence of an expected notice unless `silence=True`. The specification reports the comparison.
- Fixed the risk schedule choosing between two equally common notice sources in an order that varied from one process to the next, which made forecasts that use notice silence differ slightly between runs.
- Added the historical SEC form and pending-target selection rules to the risk extra. Daily acquisition readings use those rules and record the triggering form for announcements.
- Added cited acquisition filings to the base, Map and risk inputs, including events reported by targets.

- Added dated examples to Map for Skyworks, Cirrus Logic, NVIDIA and Microsoft. Customer percentages retain the filing’s approximation qualifier.

- Expanded the base with nine dated readings from six more companies, including unnamed customers and three deals followed through closing or termination.
- Added daily growth and business mix updates to the base, including support for readings published after the day’s filings.

- Added package checks on Linux and macOS, offline diagnostics and a cited Skyworks example with `stated demo`.
- Added local Map browsing by date, name, CIK and filing ticker, with links to counterparties and evidence.
- Included dated growth, business mix and selected Skyworks disclosures in the base. New catalogs include their definitions, citations and relationships. Existing bases receive them through `stated pull`.
- Made layer downloads check predecessor chains and file identities before applying changes. A failed initial catalog setup can be retried.
- Added typed imports from CSV Sources, formula input citations, dated security membership and supplied trading calendars.
- Limited historical Ask context by cutoff and carried evidence availability into feature exports.
- Added local factor trials, issuer splits, within-sector permutations and saved comparisons with evidence.
- Added one-day and 21-day covariance forecasts with share classes, peer correlations, business mix, options, earnings schedules, pending acquisitions and responses to large moves. Saved forecasts include peer correlations. Added return attribution and a scorecard for securities and portfolios.
- Added a seeded factor and risk replay, read-only Factors and Risk views and a standalone exporter for the website map format.

See the [capability matrix](docs/capabilities.md) for reproducible examples and measured limitations. These changes are in the development tree. The example contains selected excerpts. It does not distribute a populated economy-wide map.
