# The base layer

The base is a published, read-only graph of US public companies, their SEC filings and [dated readings from those filings](capabilities.md#map-coverage). You can search the [Stated SEC filings dataset](filings-dataset.md), open the map and trace a feature value to the passage it cites in the same research folder.

It is a starting point. Every user gets the same file, and SEC filings are among the most widely read documents in the market, so a feature built only from the base layer is one anyone can build. An edge is more likely to come from what you add on top: your own documents, your own subjects and your own feature definitions.

This guide covers what the base layer holds, how to start from it and keep it current, how its contents behave at a past cutoff, what it leaves out, and how to bring your own data.

## What it holds

| Part | Contents |
| --- | --- |
| Companies | An Entity for every domestic SEC filer that has been in the Russell 1000 index at any time since 2016, with its CIK. |
| Filings | A Source for every annual report (10-K), quarterly report (10-Q), proxy statement (DEF 14A) and current report (8-K, with each exhibit 99 filed with it, such as a results release) those companies have filed since 1 January 2016, whether or not the company was in the index that day. Each holds the document's full text as Markdown and is linked `about` its company, and about each other covered company a joint filing was made for. |
| Readings | Organic revenue growth and its basis, business mix by line of business, and selected customer and deal disclosures. Includes definitions, dates and cited passages. |
| Filing labels | On each Source: the time the SEC accepted it (`published`), the company's name and tickers on the filing day, `form`, `document`, `accession`, `filed`, the `period` it reports on, a report's `fiscal_year` and `fiscal_period`, an 8-K's `items`, and its address on sec.gov (`url`). A label the filing's own data does not bear out is left empty, so one that is present can be relied on. |
| Passages and embeddings | Every document split into passages of up to 2,000 characters, each with its embedding by OpenAI's `text-embedding-3-small`, so a search needs no indexing on your machine. |

A version is named for a filing day. `2026.12.01`, the original full download, holds everything filed up to 1 December 2026. Each later filing update adds the documents published since the one before and is named for the last filing day that had ended when it was made. It can include filings the SEC accepted that evening, which the SEC dates the next business day.

The filing day tells you how far the documents go. Each reading has its own date. A new filing does not imply that a company’s features have been read again. Some readings are estimates, including classifications of revenue by business line. Open the evidence to distinguish those judgments from reported figures.

## Start from it

There are two ways to hold the base, and they hold the same companies, filings and readings under the same IDs after a pull.

**Read it from the service (the default).** A new research folder starts from the base's catalog: companies, filing records and the readings with their cited excerpts. Each filing has labels, a text hash and a length. The combined catalog is about 158 MB to download and 566 MB on disk. A filing's text is fetched from Stated's service the first time a session opens it, checked against the hash in the catalog, and kept beside the database in `text-cache`, which holds up to 1 GB before the texts read least recently are dropped (`STATED_TEXT_CACHE_MB` changes the limit).

```bash
stated ui                           # the first run starts ~/Stated this way
stated --db FILE init --catalog     # or, without the app
```

What the service sees, and what it does not:

- **It sees which filings are opened and every question searched, and it logs the questions**: when each was asked, its cutoff date, the company or filings searched and the question, with nothing about who asked. A question can show what a feature is looking for. If that matters to you, hold the base yourself, as below.
- It never receives your feature definitions, your values, your findings or your own documents. Listing a company's filings and applying a cutoff happen on your machine, from the catalog.
- A search inside a company's filings is started by the service, which returns candidate passages; they are scored and cut into excerpts on your machine with your own key, as for any search. A citation is always resolved against the filing's whole text, which is checked against its hash.
- Feature runs need the service to be reachable. Text already in the cache is read without it. A request that cannot connect, or that the service is too busy to answer, is tried again three times over about seven seconds before it fails.

**Hold it yourself.** The full base carries every filing's text, passages and embeddings, and nothing leaves your machine. The download is about 11 GB and opens out to about 34 GB. It is too large to copy into another database, so it becomes your research database, and your own work goes in a layer beside it in the same file.

```bash
curl -O https://data.statedlabs.com/base/base-2026.12.01.sqlite.zst
zstd -d base-2026.12.01.sqlite.zst
stated ui --base base-2026.12.01.sqlite
# In another terminal, update the original filing snapshot before working offline.
stated pull
```

`zstd -d` checks the download as it unpacks it, and the `.zst` file can be deleted afterwards. The first run moves the unpacked file to `~/Stated/research.sqlite`, gives it a layer for your work and opens the app. Without the app, put the file where you want the database and run `stated --db FILE init` followed by `stated --db FILE pull`. A firm can also run the service for its own folders: `stated serve` over this file, with `STATED_SERVICE` set to its address on each machine (see [Serving a database](cli.md#serving-a-database)).

Either way `stated layers` lists your layer and the base with its version, and `STATED_SERVICE=0` turns reading from a service off. One limit for now: a research folder that already exists cannot be moved onto the base or from the catalog to the full file, so start a new one.

A search finds passages by meaning, which takes one call to embed the question with the model that embedded the base, before the reranker that every document search uses. When you hold the base, the `OPENROUTER_API_KEY` that document search already needs covers both, so there is nothing more to set; if `OPENAI_API_KEY` is also set, the question is embedded at OpenAI directly. When the service holds it, the service embeds the question and your key is used for the reranker alone.

## Keep it current

```bash
stated pull
```

One command updates the base. It checks each download, adds new filings and readings, and leaves your own work in place. A folder with the latest filings but no readings gets a one-time update of about 27 MB. The filing day shown by `stated layers` can stay the same. A repeat pull with no new material downloads only the version list.

Filings arrive first. Once the published growth and business mix readings are ready, another pull picks them up even if you already have that filing day. The update includes the growth basis, changes to business lines and their dated evidence. The curated customer and deal examples stay at their original dates. Check each reading’s date to see what was available at a cutoff.

The filing list at `https://data.statedlabs.com/base/` describes one chain from the first release. The [first combined catalog and update](../stated/catalog/base.json) are pinned to the December 10 filing change. Later filing changes apply to the same base. A new catalog installation finishes all updates before the database appears.

If a transfer fails, retry to resume from the last complete change. A conflicting definition or record in your own work stops that update without overwriting it. Keep the existing folder and use a fresh folder to inspect the published version.

## Find a company and its filings

```bash
stated list --kind Entity --where 'cik="0000320193"'
stated --as-of 2020-06-30 sources ENTITY_ID
stated --as-of 2020-06-30 search-documents "share repurchase authorization" --about ENTITY_ID
```

- **Find a company by its CIK**, the SEC's number for a filer, which never changes. The dataset's [company list](https://data.statedlabs.com/companies.json) gives each company's CIK with its latest name and tickers. `stated search NAME` also works, on names as they were filed: a company's Entity is named as on its earliest filing here, and each filing's description carries the name of its day.
- **`sources ENTITY_ID`** lists the company's filings. Each is described in a line, such as `Apple Inc. 10-K filed 2019-10-31, fiscal 2019 FY, for the period ended 2019-09-28`, so a session can pick the report it wants without opening one.
- **`search-documents QUESTION --about ENTITY_ID`** searches every filing of one company, and `--source-id SOURCE_ID` searches inside named documents. A search that names neither covers your own documents and every filing in the base. The base is too large to compare passage by passage and has no keyword index, so it is searched through an index over all of its passages, which we build and publish with it. A research folder on the catalog passes the search to the service, which holds the index. When you hold the full base, `stated index-vectors --fetch` downloads the index (about 0.6 GB; it needs `pip install "stated-ai[index]"`) and adds whatever was filed since; `stated index-vectors` builds one yourself, which takes hours (see the [CLI guide](cli.md)). The index gives a shortlist of 500 passages, which are then compared exactly, so a search of everything can miss a passage that a search inside its company finds: when you know the company, name it.

## At a past cutoff

A session opened at a cutoff sees a filing from the day the SEC accepted it, and its link to its company from the same day, so `sources` and `search-documents` at any date return exactly what had been filed by then.

- **A cutoff is a whole day, in UTC.** A session at a date sees everything accepted up to the end of that day in UTC, which is 7 or 8 in the evening in New York. That includes filings made after the US market closed, as most results releases are. Treat a value at a date as known before the next day's open, not at that day's close. Each Source keeps the exact acceptance time in `published`.
- **No record carries a later name.** A company's Entity keeps the name on its earliest filing here, however it was renamed since, and each filing carries the name and tickers of its day. Tickers change and are reused; match companies on CIK.
- **The list of companies is not point in time.** Entities are reference data, seen at every date, and the companies were chosen by index membership at any time since 2016. A company that was acquired in 2018 is here for the years it filed, which a survivorship-free backtest needs. But a company is also here for the years before it entered the index, and the base does not say who was a member when. Choose each run's subjects from your own universe as of each date.

## What it does not provide

- **An edge by itself.** Everything in the base layer is public, the same for every user, and drawn from documents that many data vendors already parse.
- **Market data.** No prices, returns, volumes, corporate actions or index membership. `stated feature-table` writes one row per subject and day, ready to join to market data from your own provider.
- **Complete financial statements as data.** Financial statements are in the filings as Markdown tables. For a fundamentals history, use XBRL data or a fundamentals vendor, loaded with `stated ingest-table`.
- **Other issuers.** No companies that file only foreign forms (20-F, 40-F, 6-K), no private companies, and no subjects other than companies, such as markets, products or deals.
- **Other documents.** No amended filings, exhibits other than exhibit 99, registration statements, insider trades, institutional holdings, earnings call transcripts, news or research. Images and charts in a filing are left out, as are exhibits filed as scans.
- **Complete relationship coverage.** A missing link can mean the company or date was never covered. Customer and pending deal counts cover [selected filings](map.md#additional-disclosure-sample) from seven companies. The broader [acquisition filings](map.md#acquisition-filings) include reports by buyers and targets with quoted evidence. Upgrade Stated and run `stated pull` to add them to an existing base.

The dataset's [known limits](filings-dataset.md#known-limits) apply to the text and the labels here as they do there.

## Bring your own data

What a model can learn from depends on what its features can see. The usual sources of an edge are documents other users lack (licensed transcripts and news, broker research, expert-call notes, industry publications, regulatory filings outside the SEC), subjects the base layer does not cover (private companies, products, markets, deals), and feature definitions that ask what others have not thought to ask.

Use [Documents.add](python-api.md#bring-your-own-documents) to load a CSV or DataFrame into a local database or an existing workspace. For the lower-level graph API, your documents and records go in your own layer, beside the base. To make a document usable at past cutoffs:

1. **Ingest it with the date it became public** as `published`, not the date you obtained it. A Source without a date is never seen at any cutoff.
2. **Split it with `OPENROUTER_API_KEY` or `OPENAI_API_KEY` set**, so its passages are embedded by the same model as the base's and one search of a company covers its filings and your documents together.
3. **Link it `about` each subject, at that date as the cutoff**, so a session sees the link exactly when it sees the document. Find a company's Entity by its CIK, or create an Entity for a new subject.
4. **Mark licensed text `"redistributable": false`**, so that if you ever publish your layer, its text, passages and summaries are withheld.

```bash
stated ingest acme-q2-2025-call.txt --input - <<'JSON'
{"author_id": "researcher", "description": "Acme Corp second-quarter 2025 earnings call transcript",
 "attributes": {"published": "2025-07-24", "publisher": "Acme Corp",
                "document_type": "earnings call transcript", "redistributable": false}}
JSON
stated chunk SOURCE_ID
echo '{"author_id": "researcher"}' | stated --as-of 2025-07-24 link SOURCE_ID ENTITY_ID about --input -
```

A document about several subjects gets one `about` link to each. Load many documents with a short script over the [Python API](python-api.md): `ingest_source`, `chunk_source`, `embed_source`, then `create_link` from a `RecordStore` opened with `as_of` set to the publication date.
