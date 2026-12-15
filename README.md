# Stated

**Turn filings into dated, cited features for systematic research.** Define a question once, run it across companies and dates, and export the answers as a table. Inspect the passages behind each value.

For example, how much of a supplier's revenue comes from Apple? Stated selects documents available at each cutoff and checks quotations against the source. A model can still misread a passage or remember later events. Review the evidence before using a feature in a historical test.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)

[Install](#install) · [Run your first feature](#run-your-first-feature) · [Build features](#build-features) · [Feature guide](docs/features.md) · [CLI](docs/cli.md) · [Python API](docs/python-api.md) · [Status](#status)

## Install

You need Python 3.12 or later built against SQLite 3.51.3 or later with FTS5. Ask and agent sessions need [Claude Code](https://code.claude.com) or [Codex](https://openai.com/codex) signed in to your own account. Browsing local data needs neither an agent nor a model key. The steps install [pipx](https://pipx.pypa.io) with Homebrew; on Linux, use your package manager.

```bash
brew install pipx
pipx install "stated[cli] @ git+https://github.com/Implied-Capital/Stated.git"
stated doctor
stated demo
```

`stated doctor` checks the installed Python, SQLite, bundled files and workspace offline. Resolve any `blocked` checks first. An `optional` check tells you which additional capability needs setup. See [diagnostics](docs/cli.md#diagnostics) for the JSON report.

## Run your first feature

For an offline tour, [inspect a completed reading](#check-a-filing-offline).
To create a new feature, sign in to Claude Code and run this example once
in a new folder. It uses one Haiku 5.5 request on a bundled 10-K excerpt.
The excerpt is short enough to skip reranking.

```bash
stated demo --prepare-only --folder ./first-feature
db="./first-feature/skyworks.sqlite"
company=8eea5931-b8a1-5b0d-9709-8fa56333e45a

stated --db "$db" define-feature --input - <<'JSON'
{"author_id":"researcher","key":"apple_revenue_share","type":"number",
 "min":0,"max":1,"units":"fraction of revenue",
 "instructions":"What share of net revenue came from Apple in the latest fiscal year? Include indirect sales. Express as a fraction. Return null if undisclosed."}
JSON
stated --db "$db" schedule-feature apple_revenue_share --input - <<'JSON'
{"every":"quarter","start":"2025-12-31"}
JSON
stated --db "$db" run-features apple_revenue_share --subject "$company" \
  --reading filing --form 10-K --to 2025-12-31
stated --db "$db" values apple_revenue_share
stated --db "$db" feature-table --feature apple_revenue_share \
  --from 2025-12-31 --to 2025-12-31 --out ./first-feature/share.csv
```

Look for `0.67` in `share.csv`. The filing became public on November 7, 2025.
The feature measures what was known on December 31. Check the excerpt in
`values` to see how the direct and indirect sales were counted.

For full filings, [set up search and run a small sample](docs/cli.md#read-one-filing).
Use `stated --help` for the feature workflow and `stated --help-all` for every command.

### Check a filing offline

`stated demo` opens a separate example in `~/Stated-demo`. It reuses that folder on subsequent runs. No downloads, model calls, credentials or skill installation are needed after installing Stated. Open **customer_concentration**, select **Skyworks Solutions**, then open **Apple** under **Members standing**. Check the 67% figure against the 10-K excerpt. It includes direct and indirect sales in fiscal 2025. Open **proposed_acquisitions** to inspect Qorvo and the terms of the proposed deal.

In **Map**, choose the Skyworks example to open July 9, 2026. Expand **Products** under **Source excerpts** to read how Skyworks describes its semiconductors. Open the customer claim to see the excerpt, or follow Apple to see the same relationship from the other side. Use **Back to company** and change the date to October 27, 2025. The proposed transaction and the later annual report should disappear. The link to full feature history leaves the dated view.

To compare dates without opening a browser, run the following commands.

```bash
stated demo --prepare-only
db="$HOME/Stated-demo/skyworks.sqlite"
skyworks=8eea5931-b8a1-5b0d-9709-8fa56333e45a
stated --db "$db" --as-of 2025-10-27 relationships "$skyworks"
stated --db "$db" --as-of 2026-07-09 relationships "$skyworks"
stated --db "$db" --as-of 2026-07-09 source-text 783e84fe-539b-5003-a7a4-6f6e9c58bd2e
```

The first read has no relationships in this sample. The second shows Apple and Qorvo. The [October 28 filing](https://www.sec.gov/Archives/edgar/data/4127/000110465925102806/tm2529220d2_8k.htm) gives the terms. The [June 12 filing](https://www.sec.gov/Archives/edgar/data/4127/000110465926073096/tm2613769d1_8k.htm) still describes the merger as proposed. That is the last evidence in the example.

The last command prints the product description in Item 1 of the [November 7 annual report](https://www.sec.gov/Archives/edgar/data/4127/000000412725000085/swks-20251003.htm). The passage gives no revenue split. Each of the five excerpts from these three filings retains its original Markdown byte range and document hash. They come from [Stated's base](https://statedlabs.com/data/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) for the compilation). If a previous demo version occupies the default folder, run `stated demo --folder ~/Stated-demo-2` and use that folder for the commands above.

### Start your research folder

`stated ui` creates a research folder at `~/Stated`, installs the bundled skills for your agent, and opens the app in your browser. A new folder starts from the base layer's catalog (about 158 MB to download). It includes companies, SEC filing records since 2016 and [dated readings](docs/capabilities.md#map-coverage) with their evidence. Open **Map** and choose Cirrus Logic to see how much it sold to Apple. Expand **Evidence and reading** to check the percentage and the sales channel. **Back to examples** restores the original date. Open **Features** for the values over time. A filing's text is read from Stated's service when a session opens it, and searches of filings go to that service, which logs the questions searched. To keep everything on your machine, [download the full base](docs/base-layer.md#start-from-it), about 11 GB compressed and 34 GB unpacked. Start with `stated ui --base FILE` for that file or `stated ui --empty` for no base. Run `stated pull` to bring an existing base up to date.

To work on Stated itself, clone the repository anywhere but `~/Stated`, which the app uses for research, and install it in editable mode (`python -m pip install -e '.[cli]'` inside a virtual environment); `stated` then runs from your checkout.

## Data

Stated holds documents as text, each with the time it became public, so a reader at any date sees only what had been published by then. It starts from a published [base layer](docs/base-layer.md) of companies, their filings and what agents have read from them. New filings arrive each filing day. The same `stated pull` command picks up new growth and business mix readings when they are ready. A research folder starts from the base's catalog and reads text from Stated's service as it is wanted; the full base is also one file to download.

```bash
stated list --kind Entity --where 'cik="0000320193"'     # a company, by its SEC number
stated --as-of 2020-06-30 sources ENTITY_ID              # what it had filed by that date
stated source-text SOURCE_ID                             # a document's text
stated pull                                              # update filings and readings together
```

Your own documents go beside the base, in your own layer: transcripts, news, research, anything in text. `stated ingest` takes a document with the date it became public, and `stated ingest-table` takes a CSV file as one dated release, so a value can cite the row it came from. The base layer guide covers [bringing your own data](docs/base-layer.md#bring-your-own-data).

## Search

A search returns the passages that answer a question, each with its place in its document, so it can be cited. It looks inside one company's documents, inside documents you name, or across every document, and at a cutoff it finds only what had been published by then.

```bash
stated --as-of 2019-06-30 search-documents "customers that account for more than ten percent of revenue"
stated --as-of 2019-06-30 search-documents "share repurchase authorization" --about ENTITY_ID
```

`search-documents` needs `OPENROUTER_API_KEY` set, for the model that scores passages (see [Use your own agent](#use-your-own-agent)).

The service behind the base layer is open, and answers the same search over HTTP with nothing installed. It returns the nearest passages by embedding, unscored, with the company, form and date of each document they come from; `search-documents` scores them and cuts excerpts. It logs the questions searched, and nothing about who asked.

```bash
curl "https://api.statedlabs.com/v1/search?q=customers+that+account+for+more+than+ten+percent+of+revenue&as_of=2019-06-30&limit=5"
```

The [CLI guide](docs/cli.md#serving-a-database) lists the service's requests, and how to run the same service yourself. When you know the company, name it: a search across everything works from a shortlist and can miss a passage that a search inside the company finds.

## Ask a question

The app's Ask view takes a question, an optional date and how long to spend: one minute or five. One session of your agent answers it from the graph and its documents. The session only reads: it writes nothing to the graph and does not use the web, and with a date it sees what could be seen on that date. Its answer is a short document whose every source is a record or a document's own words, checked before it is shown, and each source opens to what it rests on. Follow-ups use only earlier questions and answers with the same cutoff. Questions without a cutoff share context only with other unrestricted questions in the thread. Questions and answers are kept in a file of the app's own beside the database, never in the graph. A session uses your agent's own login, so it counts against your plan there.

## Build features

[Run a three-company example](docs/examples/feature-run/) to see the difference between a new value, a confirmation and the time its evidence became public. The example can replay frozen responses offline or use a signed-in harness.

[Build a two-year panel](docs/examples/feature-run/#combine-tables-and-reports) from the same reports and dated tables, then check a historical Ask answer against both sources.

A feature is a question you would put to an analyst, written once and answered for every subject on every date you schedule. The answer is a typed value (a number, a count, yes or no, or one of a fixed set of categories) that describes the subject as it stood on that date. Agents never forecast: they describe, from what was published by then, and the predicting is left to your models. The [feature guide](docs/features.md) explains why that keeps hindsight out and how to write features that need real analysis.

```bash
stated define-feature --input - <<'JSON'
{"author_id": "researcher", "key": "uninsured_share", "type": "number", "min": 0, "max": 1,
 "units": "fraction of total deposits",
 "instructions": "Share of the bank's total deposits not covered by deposit insurance, as of the latest balance sheet the bank has reported. Add estimated uninsured domestic deposits to foreign deposits, which are uninsured, when they are disclosed separately; divide by total deposits. Use the bank's own estimates. Null when the bank has not disclosed an uninsured estimate."}
JSON

stated schedule-feature uninsured_share --input - <<'JSON'
{"every": "weekday", "start": "2021-01-04"}
JSON

stated run-features uninsured_share --subjects-file banks.txt --workers 4
stated feature-table --from 2021-01-04 --feature uninsured_share --out features.csv
```

- **Define** a feature once: what to measure, the type of its values, and when the answer is unknown. The stated-feature-design skill helps turn an idea into definitions that describe rather than predict.
- **Schedule** when a value is due for each subject: every day, weekday, week, month or quarter.
- **Run** the due dates. For each subject, in date order, a fresh session of your own Claude Code or Codex opens at that date's cutoff with the web off. Stated shows it only the sources published by then, and it writes the value linked to the evidence it rests on, or confirms the last one still holds. A value with no new document about the subject since it was last read is confirmed without a session, so runs follow the flow of documents rather than the calendar. Subjects run in parallel, and a stopped run picks up where it left off when you run it again. Codex's sandbox can still read files on disk, so keep later documents out of its reach.
- **Derive** features that are formulas over other features; Stated computes them, never an agent.
- **Export** the daily table: one row per subject and day, each feature's value, the date it last changed, the date it was last checked and the UTC time its latest supporting evidence became available (`KEY_available`, blank when unknown).

You can also [load published readings](docs/features.md#read-a-published-release) of organic revenue growth and business mix with `stated import-release`. This checks the quoted filings against the base without running a model.

Values come from three kinds of feature: **agentic**, read by an agent at the cutoff; **imported**, taken by code from a dated table of structured data such as XBRL financials; and **derived**, computed by formula. A fundamental model is built from them, with agentic and imported inputs and derived outputs. The [feature guide](docs/features.md#kinds-of-features) covers each, and what is built so far.

Run the commands in your research folder, or point `STATED_DB` at its database. A subjects file holds one Entity ID per line. Sources must carry the date they became public and be linked `about` their subject, since a source without a date is never seen at any cutoff.

To look over what a run produced, open `stated ui`: every definition with its schedule and coverage, then each subject's latest value, when it last changed and was last checked, and how many values are dated on or before the day the instructions were written, which may carry hindsight. A subject opens to its values over time, each opening to the evidence it rests on, with anything a cutoff on the value's date could not have seen marked.

## Factors

Do companies with more of their sales in a particular business move together? Suppose a company earns $25 million from wireless chips on $100 million of sales. Its exposure to that business is 25%. A [factor report](docs/factors.md) estimates how much returns varied with that exposure on each trading day, after accounting for controls such as industry and size.

Bring your own [returns, membership and trading calendar](docs/examples/tables/). Stated uses the latest eligible reading before each return interval. Open **Factors** in the local app to see coverage, failed estimates and comparisons with shuffled exposures. Follow a company back to the evidence for its reading.

## Risk

The [risk model](docs/risk-statistics.md) estimates how much individual stocks may move and which ones may move together. It learns from returns, industry membership and stock characteristics. The [full model](docs/risk-statistics.md#run-the-full-model) can also use business mix from the map, earnings notices, option prices and the terms of pending acquisitions. It accounts for multiple share classes of one company and for stocks that keep moving together after the model accounts for their known similarities.

Save forecasts for the next trading day and the next 21 trading days. Open **Risk** to inspect a company or pair, see how the model breaks down a realized return and compare forecasts against the same subsequent returns.

For fixed portfolios, Risk also shows [experimental value at risk and expected shortfall](docs/risk-statistics.md#portfolio-losses) and the probability of losses above a selected threshold. Check how often and how far subsequent losses exceeded 99% VaR, both overall and after market selloffs.

Run `python docs/examples/risk/main.py` after installing the risk extra to try the full model on invented inputs. The [comparison example](docs/examples/risk/) creates a factor report and two sets of risk forecasts for 32 simulated companies. Run it from a checkout in an environment with the supported Python and SQLite versions.

```bash
python -m pip install '.[cli,factors,risk]'
python docs/examples/risk/example.py simulated-market
stated --db simulated-market/research.sqlite ui --empty
```

The example plants a known effect so you can check the estimate. Performance on real data depends on your inputs and the period you test.

## Use your own agent

Five skills teach an agent the graph. `stated ui` installs them; for any other harness, copy the folders under `stated/skills/` into its skills directory.

- **stated-research**: find what the graph holds, ingest and cite sources, and, in a session at a cutoff, record findings and revise them as evidence changes; every other skill uses it for its commands.
- **stated-feature-design**: turn an idea for something to measure into feature definitions whose instructions describe state as of a date rather than forecast, review existing definitions against the same tests, and decide which features share a run.
- **stated-state**: produce one feature's value for a subject as of a cutoff date, following the feature definition's instructions over everything a reader on that date could see, or computed by its formula from other features.
- **stated-model**: maintain a company's driver model as of a cutoff for a dynamic-model feature, whose output is the feature's value.
- **stated-answer**: answer a question from the graph and its documents in a session that only reads, as an answer document whose every quote and charted figure `stated check-answer` checks against stored text.

Point a session at the folder with `STATED_DB=/path/to/research.sqlite` and ask it to use the skill. The [CLI guide](docs/cli.md) covers every command, and the [Python API](docs/python-api.md) is there for agents and tools you write yourself:

```python
from stated import RecordStore

with RecordStore("research.sqlite", as_of="2024-03-31") as db:
    for record in db.search_records("customer concentration", kind="Finding"):
        print(record.as_of, record.text[:80])
```

Document search and the model-written document summaries use OpenRouter; set `OPENROUTER_API_KEY` in the agent's environment to turn them on. With that key set, `stated chunk` also embeds each passage (OpenAI `text-embedding-3-small`, asked through OpenRouter) and stores the vector; if `OPENAI_API_KEY` is set as well, embeddings are asked of OpenAI directly, and the vectors are the same. A document search inside named documents (`--source-id`) or one company's documents (`--about`) reads every passage when there are 50 or fewer, and otherwise takes the 50 nearest the question by those vectors. A search across everything takes the nearest by those vectors too: in a database of up to 25,000 embedded passages where every passage has one, and in a larger one through the index `stated index-vectors` builds (`pip install "stated[index]"` for Faiss). Without an index, a larger database is still searched by its words, as are documents without vectors. A published layer of very many documents may carry no keyword index (`stated layers` shows which): its documents are searched by scope and embedding only, and a search across everything does not cover them.

## How the graph is organised

Five record types, connected by named links:

| Record | Holds |
| --- | --- |
| **Entity** | A company, facility, product or market. |
| **Source** | A filing, transcript, release or page, with its text captured so quotes can be checked, or a table of structured data released on one date, cited row by row. |
| **Finding** | A statement to build on or challenge, labelled disclosed, inference or assumption, citing its source. |
| **Model** | A company's driver model, its inputs and formulas dated by the cutoff each was written at. |
| **Variable** | A model input or output, or a feature value, with its value, units, periods and the evidence it rests on. |

Links such as `about`, `supported_by`, `depends_on`, `updates` and `contradicts` carry the reasoning: a Variable depends on a Finding, which is supported by a Source. Models are checked with `stated check-model`, which recomputes every output's formula from the stored inputs as they stood at the session's cutoff.

The graph is layered. The **base layer** is a published, read-only graph of companies, their filings, feature values and relationships. When starting from a full base, the file becomes the folder's database, and `stated ui --base FILE` or `stated --db FILE init` gives it a layer for your work. Your own layer holds what your agents add on top, including corrections to base records. A small published layer, such as a colleague's export, is attached with `stated attach-layer` instead. Knowledge belongs to the folder, not to any one conversation or harness: a fresh session, on either harness, picks up exactly where the last one left off.

The graph can also be read **as of a date**. Every record carries the date its contents are as of, and a session opened at a cutoff sees only the sources published by then and what sessions wrote at or before that cutoff; what it writes is stamped with the cutoff in turn. Findings, Models and Variables are written only at a cutoff, so each says which date it is as of; without one the graph takes only Entities, Sources and the links between them. That is what lets agents describe a company's state at a past date from the evidence that existed then, with their work checkable against the dated record rather than against hindsight. [Features](#build-features) are built on this: each value is a Variable written at its date's cutoff, while the feature definitions are kept beside the graph rather than in it, since they are procedures, not knowledge.

## Other capabilities

You can use any of the six parts on its own.

- **[Data](#data)** stores documents as clean text with their publication times alongside dated tables you supply.
- **[Search](#search)** finds passages that answer a question, in one company’s documents or across all of them, as of any date.
- **[Ask](#ask-a-question)** answers a question from the map and its documents in a read-only session and checks every citation.
- **[Features](#build-features)** write a typed value to the map for every subject and date you schedule, each tied to the evidence behind it.
- **[Factors](#factors)** measure how returns vary with a feature across companies, accounting for other exposures.
- **[Risk](#risk)** forecasts volatility and how stocks move together over one or 21 trading days.

See [what you can reproduce](docs/capabilities.md) for the inputs, coverage and measured limits of each part.

## Status

Stated is early software. The database format changes without migrations; recreate a prototype database when it does.

What exists today:

- The CLI, the Python API and five skills, which teach an agent to work with the graph, design a feature, write a feature's value at a date, maintain a company's driver model at one and answer a question without writing. The skills work in Claude Code and Codex.
- Ask, read-only: a question asked in the app is answered by one `--read-only` session, which can search and read and nothing else, as of a date if the question carries one. Its answer document is checked by `stated check-answer`: every source is a record or a document's own words, and every charted figure is one Stated holds. Questions and answers live in the app's own file (`stated.ui.threads`), never in the graph. A question that names no company is searched across every filing in the base, through the service's index over all of its passages.
- Features end to end: definitions, schedules, `run-features`, derived features and the daily `feature-table`. The [oil and gas example](docs/examples/oil-and-gas/) runs three features weekly on 18 producers from January 2025 to December 2026, on the hosted base layer, with the definitions, the exported table and its known limitations.
- Structured data as Sources. `stated ingest-table` preserves the original CSV. [`stated import-feature`](docs/features.md#import-a-feature-from-a-table) maps rows to typed values with release dates, exact row citations and links to earlier readings of the same period.
- `stated ui`, a local app that writes nothing to the graph. Map shows business lines, counterparties and cited passages at a date. Features shows definitions, schedules, coverage, values over time and their evidence. Ask takes questions and shows their answers. Factors and Risk display saved trials, forecasts and their evidence.
- A base layer built from the [SEC filings dataset](https://statedlabs.com/data/#sec-filings): every annual, quarterly and current report and proxy statement since 2016 of every company that has been in the Russell 1000 since then, in full text, each dated to the minute the SEC accepted it, linked to its company, split into passages and embedded. The same base holds organic revenue growth, business mix and acquisition filings from buyers and targets, and selected customer and pending deal disclosures. It is [one file to download](docs/base-layer.md#start-from-it), about 11 GB compressed and 34 GB unpacked. A research folder that already exists cannot yet be moved onto it. A new version is published each day there are new filings, and [`stated pull`](docs/base-layer.md#keep-it-current) brings a folder started from it to the latest.
- A small [offline map](#check-a-filing-offline) and a [base release builder](docs/features.md#build-a-base-release) for published growth and business mix. Read dated, cited relationships from both ends with `stated relationships` or export a set with `stated members`. The app lists its members. The [map design](docs/map.md) describes the small relationship trial and remaining coverage limits.
- [Factors](docs/factors.md) with daily returns, controls, issuer splits and comparisons on held-out data.
- [Risk](docs/risk-statistics.md) with covariance forecasts, return attribution and paired comparisons for securities and portfolios.
- Dynamic-model features: a company's driver model kept as of each cutoff, its inputs, drivers and formulas dated by the session that changed them, and its output the feature's value. None has been run at scale yet.

What is being worked on: a first run of a dynamic-model feature against a static template, quarterly updates as filings land, runs across many companies and years, and measuring how much hindsight still leaks into values.

## Contributing

See [Contributing](CONTRIBUTING.md) for setup and scope, [Security](SECURITY.md) for sensitive reports and the [changelog](CHANGELOG.md) for recent changes. Run the tests from a checkout.

```bash
python -m unittest discover -s tests -v
```

Install `.[cli,index,evaluation,published,risk]` to run the full suite without optional skips. To reproduce the pull-request checks on macOS or Linux, run these from the repository root with Git, Node.js and uv installed:

```bash
git diff --check origin/main...HEAD
node --check stated/ui/static/app.js
bash tools/check-package.sh 3.12
bash tools/check-package.sh 3.15
```

The script uses a uv-managed Python, checks its linked SQLite and FTS5, builds the source distribution and wheel, and installs the wheel in a temporary environment outside the checkout. It opens both databases and checks the UI files and skills before installing extras. It then runs the tests and offline examples from the source archive against the installed wheel. The build needs access to Python and package downloads. The tests need no model keys, hosted base or research folder.

## License and foundations

Stated code is under [MIT](LICENSE). Retrieval adapts ideas and code from [dsRAG](https://github.com/D-Star-AI/dsRAG), with storage ideas from [minDB](https://github.com/D-Star-AI/minDB). See [NOTICE](NOTICE) for third-party notices.

Stated's [compiled filing data](https://statedlabs.com/data/) and [published feature data](https://statedlabs.com/features/) carry [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) attribution. The demo credits Stated and links to the original Skyworks filings. Original documents and data you supply retain their own terms.
