# Building point-in-time features

Stated can turn a research graph into features for systematic models: numbers, counts, yes/no answers and categories that describe a company, a market or anything else as of a date, built by agents reading what was knowable on that date. This guide explains the approach, how it maps onto the graph, how to write a feature, and what Stated does and does not do about lookahead bias.

## Describe, don't predict

A model trained on text through its cutoff knows which deals closed, which drugs failed and which firms blew up. Asked in a 2021 backtest whether a merger will close, it may simply remember the answer, and that memory looks exactly like skill. Telling the model to answer "as of March 2021" does not make it forget, and masking names leaves amounts, industries and wording that still identify the case.

So agents are never asked to forecast. The work splits in two:

1. **State (agents).** At a date *t*, agents turn what was knowable at *t* into a structured description of the subject: one feature value per feature. The right value is fixed by evidence dated on or before *t*.
2. **Prediction (trained).** A separate model, fit walk-forward, maps those descriptions to outcomes. Its training window is under your control.

This works because in a description task, knowledge of the future can only show up as error; in a prediction task it shows up as skill. When the right answer is fixed by the evidence on the date, an agent that knows how things ended gains nothing by using that knowledge. All forecasting moves into the model whose training window you control.

**Example.** SVB Financial Group filed its 2022 annual report on February 24, 2023 and failed on March 10. "How likely is this bank to get into trouble?" asked at February 24 is answered by memory. "What share of deposits is outside FDIC coverage?" is not: $165.4B of $173.1B, or 96%, assembled from estimated uninsured US deposits ($151.5B) and foreign deposits ($13.9B), which the filing reports separately. Someone who knows SVB failed would get the same answer as someone frozen on February 24. The same procedure runs on every listed bank, and the predictive model learns how states like that one have tended to play out.

## How features live in the graph

| What | In Stated |
| --- | --- |
| A feature | A **feature definition**, kept beside the graph (`stated define-feature`): the instructions an agent follows, the `key` its values carry and their `type`: `number` (optionally within `min` and `max`), `count`, `boolean`, `category` with its `categories`, or `date` (`YYYY-MM-DD`); a `number` with `categories` is a [set](map.md#a-feature-whose-value-is-a-set), one value to each; optionally `units`, and a `formula` for a derived feature. |
| A subject | An **Entity**: a company, a market, a sector, a deal, whatever the instructions describe. |
| A value | A **Variable** whose `feature` attribute is the definition's ID, linked `about` its subject, carrying the feature's `key` and a `value` of its type, linked `depends_on` the Findings and Sources it was read from. Stated refuses a value outside the type; nothing else about the value is checked. |
| The date | The session's cutoff. A session opened with `STATED_AS_OF=2023-02-24` sees only Sources published by then and what earlier sessions wrote at or before then, and stamps everything it writes with that date. |
| A change | A new Variable linked `updates` the previous value, which keeps its own value and date. |
| No change | A check, `stated confirm VALUE_ID`, recording that the latest value still held on the date, instead of writing it again. |
| A schedule | The dates a value is due for each subject: every day, weekday, week, month or quarter from a start date (`stated schedule-feature`). `stated pending FEATURE --subjects-file FILE` lists the scheduled dates on which a subject has neither a value nor a check: the sessions still to run. |
| A derived feature | A definition with a `formula` over other features' keys. Stated computes it, never an agent: at every date an input changed, from the latest value of each input about the subject as of that date (`stated derive-features`, which `run-features` does after each subject's sessions). |
| The feature table | `stated feature-table --from DATE --out FILE.csv` writes one row per subject and day (or weekday): each feature's latest value, the date it last changed, the date it was last read and the UTC availability of its evidence. `stated state` gives the same values as change points. |

Definitions are procedures, not knowledge, so they live beside the graph rather than in it: every cutoff reads them alike, they never turn up in search, and each records `written_at`, when its instructions were fixed. A definition can be edited until a value names it. After that, new instructions for its key are a new definition that `replaces` it, so every value stays tied to the instructions it was made under.

The [stated-state skill](../stated/skills/stated-state/SKILL.md) teaches an agent to produce one value: given a feature, a subject and a cutoff, read what is visible, write the value or leave the previous one standing, and leave derived features to Stated.

## Kinds of features

A feature's kind is what produces its values. There are three:

| Kind | Who writes the values | From what | Built |
| --- | --- | --- | --- |
| **Agentic** | An agent session at each scheduled date's cutoff, following the instructions. | The documents and tables visible at the cutoff. | Yes: `schedule-feature` and `run-features`. |
| **Imported** | Code reads rows of a table Source and cites the exact row at its availability date. | Financial statements, market and alternative data. | [`import-feature`](#import-a-feature-from-a-table) maps scalar readings to existing Entities. See the [example tables](examples/tables/) for security and issuer inputs. |
| **Derived** | Stated, from a `formula` over other features. | The latest value of each input. | Yes: `derive-features`, which `run-features` also does. |

An imported feature is defined like any other, its instructions saying which dataset and field its values come from, but with no schedule and no formula, so `run-features` never gives it to an agent. Use one whenever the figure already exists as structured data: reading revenue out of a 10-Q's prose is slower and less reliable than taking it from the filing's XBRL, and the agents' time is better spent on what only reading can produce.

### Models built from features

A fundamental model is not a kind of feature but a pattern built from them.

- **Static models.** A model you define: agentic and imported features for its inputs and derived features for its outputs, with one structure for every subject in its scope, such as a template for oil producers (production, realized price and unit cost, with cash margin derived from them) and another for subscription software. Its outputs land in the feature table like any other feature, and calibrating them, such as how much of its guidance a company has delivered, is done on that table in your own code, on an expanding window. Choosing the template is a researcher's choice like choosing any feature: a driver you add because you now know it mattered is in-sample for the dates before you added it. This works today.
- **Dynamic models.** An agentic feature whose instructions maintain each company's own driver model at every cutoff: built from what is visible on the first date and, on each later one, its inputs updated and its structure changed only where the visible record calls for it, as when a company starts reporting a new product line. The structure differs between companies and changes over time, while the feature's value is a standard output read from the model, the same quantity for every company, so values stay comparable. The graph keeps such a model point-in-time: a driver added at a cutoff is seen from that date, and a changed input, a changed formula and a driver retired with `retired: true` are each a new version dated by the cutoff, so `check-model` at any date reads the model as it stood then. The model's output Variable is the feature's value: it carries the feature's `key` and `feature`, is linked `about` the subject and `in_model` the Model, and each version `fill-model` writes at a cutoff is the value for that date. The instructions say the value is the output of the subject's driver model, and each session then follows the [stated-model skill](../stated/skills/stated-model/SKILL.md). This costs far more per value than a static model, and each session may rebuild a little differently, so test it against a static template on the same subjects before relying on it.

## Writing a feature

A feature is a task: the instructions and output type for one agent run on one subject at one date. The best tasks demand a lot of intelligence while giving hindsight nowhere useful to go. Sophistication is not what leaks; dated knowledge is. Knowing what a springing covenant does, how revenue recognition works or what a central bank's conditional language means is the point of using an LLM. Knowing what later happened to this firm, deal or drug is the only thing that leaks.

A feature belongs in the state when it passes these tests:

- **Grader invariance.** Someone who knows what happened next would score the answer the same as someone frozen at the date.
- **Timeless, not dated, knowledge.** The work needs legal, accounting or economic expertise, not recall of the subject's later history.
- **Traceable.** Every value rests on what a reader at the date could see, linked so a reviewer can follow it, and a derived value can be recomputed from its inputs.
- **Ingredients, not judgments.** Product lists, not "competitors"; stated conditions, not "hawkishness"; guidance and its track record, not "credibility". The predictive model does the judging.
- **Same procedure for every subject.** The instructions decide how to measure, applied identically to every subject in the universe; they never decide where to dig for a particular one.

Values do not have to be figures a document states. Most good features are constructed: SVB's equity after marking its held-to-maturity securities to market appears nowhere in its filing, and has to be built from the securities note, a tax rate and the equity section. The type keeps the answer space closed. Prefer a number with units, a count, a yes/no or a fixed list of categories to a score: "relevant", "material", "key risk", "surprising" and 1–10 ratings are partly defined by what turned out to matter. Break them into fixed sub-answers instead, each its own feature.

Agents add the most where the state exists in no single document and has to be assembled, checked or computed:

| Kind of work | What the agent does | Example feature |
| --- | --- | --- |
| Reconstruction | Builds an object no document contains | Debt maturing within two years across every indenture and amendment |
| Implied expectations | Solves for what prices and consensus at the date assume | Unit growth implied by the share price, against the company's and its peers' history |
| Triangulation | Checks one source against independent others | Management claims counted as corroborated, unverifiable or contradicted |
| Consistency across a value chain | Reconciles what related companies say | Whether a distributor reports high channel inventory while its supplier reports robust demand |
| Absence | Compares disclosures with history and peers | Whether a KPI reported for the last four years stopped being reported |
| Exposure screening | Applies fixed criteria across the universe when a shock hits | Share of revenue from a newly tariffed country, as disclosed |
| Situation assembly | Reports where a process stands | Approvals still outstanding for a pending deal, and the days left on each statutory clock |

Write the instructions as you would brief an analyst who will run them on every subject: what to measure, where it is usually disclosed, how to handle the common variations, the units and period, and when the answer is `null` because nothing visible bears on it. Do not name a subject, an event or an outcome the instructions were inspired by.

## Lookahead: what Stated handles and what it doesn't

The danger is a feature that is point-in-time in form but predictive in substance, or a process that lets the future in around the edges. The leaks, and where each is handled:

| Leak | What Stated does | What is left to you |
| --- | --- | --- |
| **Outcome-defined judgments**: "material", "key risk", scores | Definitions restrict values to numbers, counts, yes/no and fixed categories. | Writing instructions that ask for ingredients. |
| **Environment**: live search, current pages, restated data, today's ticker lists | A session at a cutoff sees no Source published later, no record written later and no model-written document summary; it cannot ingest from the web or link to anything hidden. | Running sessions with web access off; ingesting documents as filed, with their publication dates, not restated data; including subjects that later failed or were delisted. |
| **Navigation**: digging into a firm that later blew up | A feature is one procedure; the universe of subjects is chosen outside the session. | Running every feature on the whole universe, not on subjects you have a hunch about. |
| **Analog selection**: choosing the comparisons | Nothing. | Writing the similarity criteria into the instructions, so retrieval is mechanical. |
| **Outcome-correlated error**: more careful work on firms that later became famous | Nothing; it can only be measured. | The audits below. |
| **Researcher lookahead**: designing features around what turned out to matter | Each definition records when it was written, and its instructions are fixed once values name it. | Deriving features from theory (run risk, asset–liability mismatch), fixing them in advance, and treating dates after a definition was written as its honest test. |

Leakage cannot be proven zero. The case is structural, backed by audits:

1. **Design.** Features give hindsight no useful outlet, so leakage that does occur shows up as error against the evidence.
2. **Provenance.** Every value rests on records a reader at its date could see; a session at a cutoff cannot link to anything later.
3. **Invariance.** Running the same task with names masked, with documents edited, or a second time should not change the answers. Repeat runs can be written to a separate layer and compared.
4. **Post-cutoff holdout.** Dates after the agent model's training cutoff are the only assumption-free test: feature quality and the feature-to-outcome relationship should hold there as well as before. Name the agent model in each session's `author_id` so values can be split by it.

## Building the history

1. **Collect documents as filed.** Ingest each filing, transcript or release as a Source with `published` set to the date it became public, and ideally `document_type`. A Source without a publication date is never seen at any cutoff.
2. **Create the subjects.** One Entity per subject, including those that later failed, merged or were delisted.
3. **Define the features**, without a cutoff, before any values. Each definition's `written_at` records when its instructions were fixed.
4. **Schedule and run sessions at cutoffs.** Give each feature a schedule, and link each Source `about` its company's Entity. `stated run-features FEATURE ... --subjects-file FILE --workers N` then works through what `pending` lists: at each (subject, date), features with no new document about the subject since they were last read are confirmed without an agent, and the rest share one fresh agent session with `STATED_AS_OF` set to the date, the web off, and the stated-state skill. The session is told which documents are new, the ones about the subject published since those features were last read, so it reads them without relying on a search to find them. Sessions therefore follow the flow of documents, not the calendar. When the instructions let evidence age out ("from a proxy filed in the last 15 months"), the answer can change with no new document, so the session records when its reading `expires`, on the value or the check, and that date gets a session too. Sessions for the same feature and subject run in date order, since each starts from the previous value; different subjects run in parallel. A run that stops is resumed by running it again. After each subject's sessions, its derived features are computed date by date. Features named in one run share a session, so name together only those that are one reading of the same documents, such as the inputs of one derived feature, and run unrelated features separately; the stated-feature-design skill says how to group them.
5. **Export** the daily table with `stated feature-table`. For each feature, `KEY_available` gives the latest UTC timestamp of the sources behind that value. It follows citations, supporting findings, formula inputs and the members standing at a set's date. A captured page counts no earlier than its retrieval. A confirmation advances `KEY_checked` and leaves availability alone. Missing evidence or a source with only a date leaves the time blank.

Use `--form` and `--item` when only particular filings can change a value. For a feature defined on proxy statements, `--form "DEF 14A"` selects proxies before limiting the initial list or looking for new filings. A match on any named form or item counts. A full session gets up to 20 matches and a command for the next page. It can still look up other evidence at its cutoff. A single reading takes the newest match, even when many other filings arrived later. If the definition gives that filing a fixed lifetime, add [`--max-age-months N`](cli.md#limit-the-age-of-a-single-reading) so Stated can expire it without asking the model.

For tool-free readings Stated passes `--no-session-persistence` to
Claude Code. This avoids accumulating a resumable session per document.
The recorded value and its citations stay in Stated. Full agent sessions
still use the harness's normal settings.

If you already located passages in each filing, pass their original UTF-8
byte offsets to a single reading in Python. Stated still chooses the
newest matching Source at the cutoff. It reads those bytes directly and
checks the evidence against the same document when writing.

```python
from stated.feature_runs import run_features

run_features(path, [key], subjects, harness=harness, reading="single",
             passage_ranges={source_id: [(start_byte, end_byte)]}, end=cutoff)
```

Use the complete Source ID and an exclusive end byte. Supply nonblank
ranges in increasing start order, at most 2,000 characters each. The usual
30-passage maximum applies. A smaller `passage_limit` rejects excess
ranges. Missing or invalid ranges for a selected Source leave its reading
pending. Omit `questions` and use the same ranges when resuming.

A daily reading covers the whole UTC day. For example, a filing accepted at `2026-10-22T20:10:33Z` can support the October 22 row even though it arrived after the US close. Use the feature after its reading day. An earlier evidence timestamp alone cannot establish when a session could have reached its conclusion.

For example, a feature defined once:

```bash
stated define-feature --input - <<'JSON'
{"author_id": "researcher", "key": "uninsured_share", "type": "number", "min": 0, "max": 1,
 "units": "fraction of total deposits",
 "instructions": "Share of the bank's total deposits not covered by deposit insurance, as of the latest balance sheet the bank has reported. Add estimated uninsured domestic deposits to foreign deposits, which are uninsured, when they are disclosed separately; divide by total deposits. Use the bank's own estimates. Null when the bank has not disclosed an uninsured estimate."}
JSON
```

and a value written by a session at February 24, 2023:

```bash
STATED_AS_OF=2023-02-24 stated contribute --input - <<'JSON'
{"author_id": "feature-run/claude-opus-5-5",
 "records": [{"ref": "v", "kind": "Variable",
              "text": "Uninsured US deposits of $151.5B plus foreign deposits of $13.9B, of $173.1B total, at December 31, 2022.",
              "attributes": {"key": "uninsured_share", "feature": "FEATURE_ID", "value": 0.955, "units": "fraction of total deposits", "period": "2022-12-31"}}],
 "links": [{"from_id": "v", "to_id": "SVB_ENTITY_ID", "relation": "about"},
           {"from_id": "v", "to_id": "FINDING_ID", "relation": "depends_on"}]}
JSON
```

`stated state --feature uninsured_share --from 2021-01-01 --to 2023-12-31` then gives each bank's values at the start of the range and at every date one changed, from its first value on.

The [oil and gas example](examples/oil-and-gas/) goes through every step on real filings: 18 producers, three features, weekly from January 2025 to December 2026, on the hosted base layer.

The [customer inventory example](examples/inventory/) follows 500 companies for 20 quarters. It measures the cost and repeatability of reading screened passages and audits both selected and skipped reports.

## Import a feature from a table

Use an existing CSV Source from `ingest-table`, an unscheduled scalar feature from `define-feature` and the Entities whose values the table supplies. No agent or model is involved. For example, suppose a table released on February 2 has columns `issuer,month,amount,released,edition`. Define `sales` as a number in USD. For a row like `0000000001,2026-01,15,2026-02-01T10:00:00Z,1`, save this mapping as `sales.json`.

```json
{"author_id":"loader", "identity":{"cik":"issuer"}, "period":"month",
 "value":"amount", "units":"USD", "published":"released", "revision":"edition",
 "nulls":"unknown"}
```

```bash
stated import-feature sales "$SOURCE_ID" --input sales.json --dry-run
stated import-feature sales "$SOURCE_ID" --input sales.json
stated --as-of 2026-02-02 values sales
```

The Python equivalent is `db.import_feature("sales", source_id, **mapping)`. Each identity field maps an Entity attribute (or `id`) to a column and must match exactly one visible Entity. Preserve leading zeros. Use the issuer for company facts. For a return use a separate security Entity per listing and a stable security ID. Resolve ticker changes and listing intervals before importing.

The period is the observation label. The value becomes visible on the later of the table release and the optional row publication, in UTC. Give an ISO date or a timestamp with a time zone. A date alone cannot establish an intraday time. Use JSON numbers and booleans, exact category labels and ISO dates. Blank values fail unless `nulls` is `unknown`. Zero is a value.

Import releases in order, one observation per subject per availability day. A March correction to January sales creates a March reading linked to January's earlier release. February still shows 15. The optional revision column names the edition in the locator. The daily panel shows the most recently released reading, even when it corrects an older period. Replaying the same Source adds nothing. A conflict or malformed row rejects the batch. A dry run tests the same writes and rolls them back. `values` includes the original row, byte offsets and value column, including through a formula's inputs.

## Read a published release

The [base](base-layer.md) includes organic revenue growth, its basis and business mix. To see what Stated holds, open Features or run:

```bash
stated pull
stated feature organic_revenue_growth
stated members business_mix --out mix.csv
```

See [coverage and exclusions](capabilities.md#map-coverage). You can also inspect a company's original [published feature data](https://statedlabs.com/features/) independently. Download its JSON and the three small files that describe the release:

```bash
mkdir -p organic_revenue_growth/companies
for file in release.json definition.json members.json companies/0000080424.json; do
  curl -fsS "https://data.statedlabs.com/features/organic_revenue_growth/$file" -o "organic_revenue_growth/$file"
done
```

```python
from stated.releases import read_release

growth = read_release("organic_revenue_growth", cik="0000080424")
print(growth.summary())
print(growth.rows[-1]["evidence"])
```

For the complete release, install the `published` extra, put `values.parquet` in the same folder and omit `cik`. Both routes also work for `business_mix`. The reader checks definitions, dates, availability, byte lengths and member totals, not the underlying filing text. It does not write to the graph. Company counts come from the rows, not the list of index members: `without_membership` flags issuers absent from that list. The `members` count is the number of business lines across all rows, including lines that stood unchanged. JSON can retain fractions of a second in `written` that the bulk file omits.

### Import the values with their evidence

For a manual comparison, start a separate research folder and use the files above to check P&G’s history. The last import skips identical readings already in the base.

```bash
stated --db builder.sqlite init --catalog
stated --db builder.sqlite import-release organic_revenue_growth --cik 0000080424 --dry-run
stated --db builder.sqlite check-release organic_revenue_growth --cik 0000080424 --scope all
stated --db builder.sqlite import-release organic_revenue_growth --cik 0000080424
stated --db builder.sqlite values organic_revenue_growth
stated --db builder.sqlite feature-table --feature organic_revenue_growth --from 2026-10-22 --to 2026-10-22 --out pg.csv
```

The October 22 row in the December 10, 2026 release has value `0.04`, basis `company_reported` and availability `2026-10-22T20:10:33Z`. The basis is also a feature, `organic_revenue_growth_basis`. For Disney use the `business_mix` folder and CIK `0001744489`; inspect each dated line with `members business_mix --out mix.csv`. The December 31, 2025 reading has three lines (38%, 35%, 27%). It has no observation period in the file; the reading date is not the fiscal year end.

The dry run resolves CIKs and filings in the installed `base` layer and reports the total bytes of distinct cited texts, before caching or compression. A different filing CIK is flagged, not treated as proof that the two issuers are the same. With a catalog, import opens each needed filing through the configured service, which sees the filing IDs. A full local base needs no network. Omit `--cik` to load all companies; check the dry run first as this can require gigabytes of text.

Import checks each quoted passage against the base's original Markdown bytes, not a file with an added metadata header. A quote without offsets must occur exactly once. Missing or ambiguous identities, unsupported quotes and conflicting values fail the import without partial graph writes. Repeating it adds no versions. These are supplied readings, not a schedule for new agent runs. Use the Features view to inspect them.

### Find evidence problems before a bulk import

```bash
stated --db builder.sqlite import-release organic_revenue_growth --dry-run
stated --db builder.sqlite check-release organic_revenue_growth --scope exceptions > exceptions.json
```

The dry run estimates uncompressed text volume for all distinct filings (`text_bytes`) and the subset with missing offsets or a different filing CIK (`exception_text_bytes`). The second command opens the graph read-only. It checks only the affected citations, using the same text access and strict matching rules as an import. Use `--scope all` to check every citation, including each member's evidence. A passage on both a head and a member counts twice.

Inspect `scope`, `checked` and `failures` together. For each failed passage the report gives the company CIK, reading date, member if present, zero-based index within its evidence list, filing identifiers and error. The command exits with status 1 if any selected passage fails. Correct the release at its source and repeat the check. Invalid release metadata or unresolved identities can stop the check before it reads text.

`evidence_ok` applies only to the selected passages. Check `identity_review_required` separately.
It flags missing membership entries (`without_membership`) and filings under another CIK
(`other_issuer_filings`). For each affected reading and document, `issuer_review` gives
the published labels, catalog entity, filing CIK, accession, URL and passage count.
A report and an exhibit can share an accession. Check which issuer the figures describe
in each document before distributing the base. A shared filing alone cannot establish identity.

The `values` command shows the catalog name in `entity` and the release row's CIK,
company name and tickers in `published_issuer`. Labels belong to the row. They do
not establish trading eligibility or change the base company's identity. Members keep
the labels from the row that wrote them. Rebuild older prototype maps from the original
release to include these fields.

## Build a base release

For maintainers, the builder takes a **sealed filings file** before any personal workspace or readings have been added. Use the original database from the filing publisher. A working research folder is refused. A catalog needs access to the text service during verification. A full base can verify the readings offline. Allow disk space for a private copy and the compressed files.

With the P&G input above and equivalent files for Disney and Skyworks, run

```bash
python -m stated.base_release filings.sqlite candidate \
  organic_revenue_growth:0000080424 business_mix:0001744489 business_mix:0000004127 --skyworks
```

Omit the CIK for a whole family from Parquet. Histories cannot overlap. The builder verifies the evidence, applies the same update an existing reader would receive and seals one base. It writes the output directory only on success. A catalog input produces a compressed catalog and a full input produces `base.sqlite`. Both produce a compressed change for existing bases, a `release.json` with coverage and hashes, and `BUILD.md` with attribution and rebuild instructions.

`--skyworks` appends the three curated customer and acquisition readings from the
[offline example](../stated/skyworks.json). The builder checks the company IDs and CIKs,
three filing identities and hashes, and five excerpts at their original byte offsets.
The customer and deal point to the original base documents. The manifest records the
example file hash and reading dates. Omit the flag to load only published features.

In Map, open Skyworks on July 9, 2026. The published business mix estimates 100%
wireless. The annual filing describes products without disclosing that allocation.
The Apple share and Qorvo proposal come from the curated readings. Change the date
to October 27, 2025 to see the earlier business mix without those later disclosures.
These examples cover one company's selected filings. They do not measure how
often an agent would find the right customer or deal.

### Rehearse an update

Start from a local copy of the filing publisher’s directory. Copy the new catalog and `changes/` file into it, keeping their names. Add the `refresh` object from `release.json` to the matching filing day in the local `versions.json`. Keep the original version chain intact. Serve that public data directory locally on port 8765. Keep personal databases outside it.

```bash
python -m http.server 8765 --bind 127.0.0.1 --directory public-base
```

In another terminal, compare a fresh catalog with a disposable copy of a folder holding the original filings. Check the personal records in that copy before and after. The second pull should have an empty `applied` list.

```bash
python -c 'from stated.pull import start_from_catalog; start_from_catalog("fresh.sqlite", "http://127.0.0.1:8765/")'
stated --db trial.sqlite pull --from http://127.0.0.1:8765/
stated --db trial.sqlite pull --from http://127.0.0.1:8765/
stated --db trial.sqlite layers
```

### Add daily readings

The publisher runs `stated.base_daily.build_update` on a disposable copy of the current public catalog after both bulk feature releases cover the filing day. It verifies the pinned definitions, compares issuer dates against the base and rebuilds the affected histories from their filings. The original issuer exclusions still apply. Previously held values and links must match. A missing history, conflicting earlier value or unresolved citation stops publication.

The builder tests the change against that disposable catalog and returns the `refresh` entry for the filing day. Publish its checksum-named file before listing it. If neither family added readings, there is no change to list. Readers simply run `stated pull`. They need no feature files, model or PyArrow.

### Hold back unresolved issuer histories

For a bulk base build, pass `--exclude FEATURE:CIK` once for each complete
issuer history to withhold. For example, the December 10 business mix release
has readings for CIK 0001364479 without a corresponding membership row. To
omit that history from a local build, run

```sh
python -m stated.base_release filings.sqlite selected-base business_mix --exclude business_mix:0001364479
```

Check the full exception report first. This example handles only the missing
membership case. Inspect cross-issuer citations and other exceptions separately.
Use a matching bulk release directory with the original four files. The
builder checks the published structure and counts before filtering. Every
retained row must still resolve to the base and pass its evidence checks.
It rejects unknown exclusions, repeated exclusions and empty selections.
It never cuts out a middle reading that other versions depend on.

`release.json` records the original SHA-256 hashes in `coverage.input_sha256`
and the omitted reading counts by CIK in `coverage.excluded_issuers`.
Coverage counts describe only retained histories. `BUILD.md` reproduces
the selection. Keep the original inputs, review reasons and supporting
evidence with the private build notes. Publish denominators and gaps with
any selected distribution.


## Not built yet

Measuring residual lookahead, how a feature and the agents producing it behave before and after the agent model's training cutoff, is still being designed. For now, run the audits above on the exported table.

Training a predictive model is outside Stated. The feature table is where it starts.
