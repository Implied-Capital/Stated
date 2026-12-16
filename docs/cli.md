# Command-line interface

Use `stated --help` for the feature workflow, `stated --help-all` for every command and `stated COMMAND --help` for its options.

With the [features extra](../README.md#install), run `stated examples` for
[four derived features](examples/README.md), `stated examples transcripts`
for [a local import and guidance ranges](examples/transcripts.md), or `stated examples factors`
for [a fit using simulated returns](factors.md#try-a-factor-with-real-exposures).
All work outside a research folder. Add `--returns FILE` to the factors
example to substitute your own data. Use `stated demo` for the local
evidence viewer.

Install from the checkout with `python -m pip install -e '.[cli]'`. This provides `stated` and its document-search tokenizer; `python -m stated` is equivalent. The [runtime requirements](../README.md#install) apply to both. The base Python library and graph commands work without the optional tokenizer.

```bash
stated --db research.sqlite init
stated --db research.sqlite create Finding --input - <<'JSON'
{"text":"PowerFrame's backlog may shift into later quarters.","author_id":"agent-a","attributes":{"basis":"inference"}}
JSON
stated --db research.sqlite search "PowerFrame backlog" --kind Finding
```

`--as-of DATE` is a global option placed before the command, or `STATED_AS_OF` in the environment, that makes every command read as a reader on that date could have: it sees Sources published by then (`attributes.published`, a date; a Source without one is never seen), Entities written without a cutoff, and every other record and link from its `as_of` stamp, the cutoff it was written at: an Entity a run created included. A Finding is seen from its stamp whatever it cites. Writes made at a cutoff are stamped with it instead of the date of the write, and cannot cite or link what the cutoff hides: the error names the record and the cutoff. A Finding, Model or Variable, and any link to or from one, is written only at a cutoff, so each says which date it is as of; without one the graph takes what loaders bring, Entities, Sources and the links between them, and refuses the rest. A record or link written at a cutoff is edited only at that cutoff, and one written without a cutoff only without one; from anywhere else, add your own record and link it `updates` or `supersedes`. A Source written at a cutoff needs `attributes.published`, a date on or before the cutoff, and `ingest --url` is off, since a fetched page carries today's date: a page fetched without a cutoff is seen from the day it was fetched, whatever `published` date it is given, and from that day when it is given none. Model-written document summaries are hidden at a cutoff, because they are written on the day they are generated. When `STATED_AS_OF` is set, `--as-of` may not name another date: the cutoff belongs to whoever started the session. The [Python API guide](python-api.md#point-in-time-reads) states the rule.

`--read-only` is a global option placed before the command, or `STATED_READ_ONLY=1` in the environment, for a session that only answers questions. The commands that search and read still run: `get`, `get-link`, `search`, `search-documents`, `list`, `links`, `connections`, `sources`, `expand`, `relations`, `relationships`, `cited-by`, `source-text`, `locate`, `get-context`, `layers`, `check-model`, `check-answer`, `state`, `feature`, `features`, `values` and `pending`, with or without a cutoff. Every other command is refused before it starts, and the database is opened so that nothing can write to it. When `STATED_READ_ONLY` is set, no command lifts it: like the cutoff, it belongs to whoever started the session.

`--db` is a global option placed **before** the command. Without it, the CLI uses `STATED_DB` when set, otherwise `research.sqlite` in the current directory. Set `STATED_DB` in the agent's environment so every session uses the shared workspace regardless of its working directory. Only `init` creates a missing database, and it safely reopens an existing one. Parent directories must exist. Use a persistent local file and the same path across agent sessions.

`search`, `list`, `sources`, `expand`, `connections` and `links` print previews unless given `--full`. A preview holds the record's `id`, `kind`, the first 200 characters of `text`, any of the attributes `basis`, `status`, `key`, `value` and `published`, and `citations` as a count when the record cites sources. Previews from `search`, `list` and `expand` end with the last editor's `author_id`, `created_by` when the creator differs, `updated_at`, `as_of` and `layer`. `connections` adds to each link an `other` preview of the record at its other end, and `links` adds `from` and `to` previews; `--full` returns links alone, with `connections` also listing the complete records. Use `get` for a complete record. Successful operations print one JSON object to stdout. Lists are under a named key: `records` from `search` and `list`, `links` from `connections` and `links`, `excerpts` from `search-documents`, `matches` from `locate` and `relations` from `relations`. `source-text` prints a JSON string, `chunk` a passage count, and missing context `null`. Operational failures emit `{"error": "..."}` to stderr with exit code 1; argument errors exit 2. Help is plain text. Document search uses the configured provider; other commands run locally.

## Diagnostics

Run `stated doctor` before first use, or `stated --db FILE doctor --json` for a specific installation and workspace. The default path matches `ui`: `STATED_DB`, then an existing `research.sqlite` here, otherwise `~/Stated/research.sqlite`. A new folder is fine. Doctor creates and removes a temporary file in the nearest existing directory to check writability. It does not initialize a folder, change graph contents, start an agent or make a network request.

The default report is plain text. With `--json`, stdout always carries the report: `ok` and a list of `checks` with `name`, `status`, `detail` and `remedy`. A `blocked` check sets `ok` to false and exits 1. Otherwise the exit code is 0, including when an `optional` feature is unavailable. A configured service, provider key or agent executable does not prove connectivity, credentials or login. Doctor is not available to read-only sessions.

## Commands

Run `stated COMMAND --help` for flags and the expected payload fields. Positional record and link IDs can be full IDs or unique prefixes of at least 8 characters; The same prefixes work for IDs inside JSON payloads, including link ends and citation `source_id`s, which are stored as full IDs. A missing ID reports `Not found: ID`, and an ambiguous prefix asks for more characters. JSON keys are the existing [Python API](python-api.md) argument names; unknown keys and keys that duplicate positional arguments are errors.

| Command | Purpose |
| --- | --- |
| `doctor [--json]` | Check the local runtime, installed resources, workspace and optional capabilities offline. |
| `import-release DIRECTORY [--cik CIK] [--dry-run]` | [Load published feature values](features.md#import-the-values-with-their-evidence) from a release folder. A dry run matches identities without fetching document text. |
| `check-release DIRECTORY --scope exceptions\|all [--cik CIK]` | Check published passages against the installed base without importing values. The exceptions scope checks missing offsets and cross-issuer filings. A failed passage gives a nonzero exit status and a JSON report on stdout. |
| `init [--layer NAME] [--catalog]` | Create or open the database. With `--catalog`, a new database starts from the [base layer](base-layer.md)'s catalog, and its filings are read from the base layer's service. `--layer` names the workspace's own layer when creating it (default `workspace`) and is ignored for an existing database. Run on a published layer file, such as the [base layer](base-layer.md), it gives the file a layer for your work, so the file becomes a workspace built on the layer it holds. |
| `layers` | List layers: the workspace's own writable layer first, then any attached read-only layers, each with its `version`, `content_sha256` and `exported_at` when published. `catalog` is true for a layer that names its documents without holding their text, which is read from a service. |
| `export-layer PATH --version LABEL [--base-layer NAME]` | Publish the workspace's own layer as a new file at PATH (never overwritten). Declare the attached layer that owns any external companies and filings. |
| `attach-layer PATH` | Attach a published layer file as a read-only layer, or bring an attached layer to the file's version. |
| `pull [--from ADDRESS]` | Bring the base layer to its latest published version: download what has been added since the version held and add it. |
| `serve [--host HOST] [--port PORT] [--log FILE]` | Answer reads of the database over HTTP until interrupted: companies, the filings about one, a filing's text and searches inside a company's documents, each at the cutoff the caller names. See [Serving a database](#serving-a-database). |
| `create KIND --input FILE` | Create one of the six record types. |
| `define-feature --input FILE` | Define a feature: `author_id`, `key`, `instructions`, `type` (`number`, `count`, `boolean`, `category` or `date`) and optional `units`, `min`, `max`, `categories` and `formula`. New instructions for a defined key give `replaces`, its current definition's ID, and keep its schedule unless they give a `formula`. A Variable whose `feature` attribute is the definition's ID must carry its key and a value of its type; see the [Python API guide](python-api.md#define-a-feature). |
| `update-feature ID --input FILE` | Rewrite a definition's instructions and type, with the same fields but `key` and `replaces`, until a value names it. |
| `feature ID_OR_KEY` | Read a feature definition, or a key's current one, with `values`, the number of Variables that name it. |
| `features [--replaced]` | List the current feature definitions by key, under `features`; `--replaced` includes replaced ones. |
| `schedule-feature FEATURE --input FILE` | Set when a value is due for each subject: `every` (`day`, `weekday`, `week`, `month` or `quarter`) and `start`, a date; `every` null clears it. A monthly or quarterly schedule keeps the start's day of the month, or the month's last day. A derived feature has no schedule. |
| `pending FEATURE (--subject ID ... \| --subjects-file FILE) [--from DATE] [--to DATE] [--limit N]` | List the scheduled dates on which a subject has neither a value of the feature's definition dated that day nor a check: `total`, and `tasks` (subject_id, subject, date) subject by subject in date order, up to the limit. The list can show up to 100,000 tasks. This display limit does not cap `run-features`, which checks the pending dates of each subject as a worker becomes available. `--from` defaults to the schedule's start and `--to` to the cutoff, or today. A subjects file holds one Entity ID per line. |
| `run-features FEATURE ... (--subject ID ... \| --subjects-file FILE) [--from DATE] [--to DATE] [--workers N] [--max-sessions N] [--session-minutes M] [--reading filing\|pair\|session] [--max-age-months N] [--passages N] [--ask QUESTION ...] [--every-date] [--form FORM ...] [--item ITEM ...] [--author ID] [--harness claude-code\|codex] [--model M] [--effort E]` | Run the dates `pending` lists for one or more features. At each of a subject's dates, in order, a feature that already has a value and no new document about the subject (a Source linked `about` its Entity) published since it was last read is confirmed without a session, by `AUTHOR/no-new-documents`, unless its latest reading (the value or its latest check) `expires` on or before the date; such a check carries the expiry forward; `--every-date` turns this off. `--form` and `--item` narrow which documents count as new, for a feature only some documents can change: with `--form 10-Q --form 10-K --item 2.02`, a session opens only when a 10-Q, a 10-K or an 8-K reporting item 2.02 (results) has been published since the last reading, and every other date is confirmed. They are matched against the Sources' `form` and `items` attributes, not their text. A document passed over this way is not listed as new to a later session, so use them only where the other documents cannot change the value. By default each feature due gets a [filing reading](#read-one-filing). With `--reading session` the features due share one tool-using agent session at the cutoff. Up to `--workers` subjects run at once; a session that leaves a feature undone stops that subject. `--max-sessions` counts agent sessions. A usage limit is waited out. Each result (`subject_id`, `subject`, `date`, `keys`, `done`, `detail`, `session`, `calls`) is printed to stderr as it ends, and a summary (`features`, `sessions`, `confirmed_without_session`, `done`, `failed`, `remaining`, `derived`, `not_derived`, `elapsed_seconds`, `usage`) to stdout; each subject's derived features are computed after its dates, as `derive-features` does. Run it again to resume; it takes no cutoff. With Codex, the sandbox can still read files on disk, so keep later documents out of its reach. |
| `derive-features (--subject ID ... \| --subjects-file FILE) [--from DATE] [--to DATE] [--author ID]` | Compute each subject's derived features (definitions with a `formula`) at every date from `--from` to `--to` on which a value of a feature they read is dated, in date order, each from the latest value of each input about the subject as of that date, a derived feature after those it reads. Where the result differs from the latest value, or there is none, a new value is written dated that day, linked `about` the subject, `depends_on` the inputs and `updates` the previous value. Nothing is computed for a date when an input has no value yet, when inputs carry different `period`s, or when an input holds a list over periods; those dates are reported with the reason under `derived`, as is a result outside the feature's type. Running it again after more inputs are written brings derived values in line. `run-features` does this for each subject after its sessions. |
| `confirm VALUE_ID --input FILE` | Record that a feature value, the latest of its definition about its one subject, still holds on the session's date, which marks that date done without writing the value again; the payload gives `author_id` and optionally `expires`, a date after the session's date on which the reading would no longer hold with no new document. |
| `get ID` | Read current record contents. |
| `update ID --input FILE` | Replace text and attributes, retaining identity and kind. |
| `patch ID --input FILE` | Change text or some top-level attributes, keeping the rest. A change to a Variable's `value` writes a new version instead (see the Python API guide) and returns it. |
| `search QUERY [--kind KIND] [--limit N] [--full]` | Search record text. Previews by default; `--full` returns complete records. |
| `contribute --input FILE` | Create several records and links in one transaction. |
| `link FROM TO RELATION --input FILE` | Connect two existing records. |
| `get-link ID` | Read a link. |
| `update-link ID --input FILE` | Replace a link's endpoints, relation and explanation. |
| `merge KEEP_ID DUPLICATE_ID --input FILE` | Fold a duplicate record into the one kept: move its links, join aliases, retire it as superseded. A link this session may not edit stays on the duplicate and is counted in `dropped`. |
| `patch-link ID --input FILE` | Change some of a link's endpoints, relation or explanation, keeping the rest. |
| `connections ID [--direction both\|in\|out] [--relation NAME] [--limit N] [--full]` | Inspect one-hop links, each with a preview of the record it reaches. |
| `sources ID [--since DATE] [--form FORM ...] [--item ITEM ...] [--offset N] [--limit N] [--full]` | List the Sources linked `about` a record, newest publication first, with `has_more`. `--since` keeps those published after a date. At a cutoff it lists only what was published by then. A document qualifies if it matches any named form or item, as in `run-features`. To continue, increase `--offset` by the number of matching records returned and keep the same filters and cutoff. |
| `links [--relation NAME] [--author ID] [--created-by ID] [--since UTC_TIME] [--after LINK_ID] [--limit N] [--full]` | List links in creation order with previews of both ends. `--since` keeps links created or edited at or after a UTC date or time, so it shows the connections others have added. |
| `list [--kind KIND] [--author ID] [--created-by ID] [--since UTC_TIME] [--where KEY=VALUE]... [--after ID] [--limit N] [--full]` | List records in creation order, optionally matching top-level attribute values. `--author` matches the last editor and `--created-by` the creator. `--since` keeps records created or edited at or after a UTC date or time, such as `2026-09-28T18:00`. Previews by default. |
| `expand SEED_ID... [--depth 1\|2] [--direction both\|in\|out] [--relation NAME]... [--limit N] [--per-record N] [--full]` | Walk links from seed records, reporting each record reached and its path. Previews by default; `--full` returns complete records. |
| `relations` | Count links by relation and the record kinds they connect. |
| `members FEATURE [--entity ID] [--from DATE] [--to DATE] --out FILE.csv` | Write the members of a feature's set as CSV, one row for each subject, member and date a member was written, changed or ended: `subject_id`, `subject`, `cik`, `feature`, `kind`, `member`, `other_id`, `other`, `other_cik`, `date`, `value`, `units`, `ended`, `id`. |
| `relationships ENTITY_ID [--kind KIND] [--limit N]` | List the relationships standing for an Entity as of the cutoff, from both ends: those it is the subject of and those linked `with` it. Each gives its `kind`, `subject`, `other`, `value`, `units`, the date of the version that stands and its `citations`. See the [map design](map.md). |
| `check-model ID [--tolerance X]` | Evaluate each formula from stored values, aligning rows by their `periods` labels, and report `checked` (key, stored, computed, matches, exact, problems) and `without_formula`; `exact` is false when a stored value is rounded. ID names a Model (its Variables, the latest version of each key as of the cutoff, leaving out retired ones), an Entity (the latest version of each feature about it, computed from one another) or a feature Variable (its formula against the versions it depends on). A stored number matches when within the relative tolerance (default 1e-4; absolute below 1). |
| `check-answer --input FILE` | Check an answer document (see the [answer skill](../stated/skills/stated-answer/SKILL.md)) against the graph and its documents and return `ok`, `problems` and, when ok, the resolved `answer` with full record IDs and each charted figure's value. It only reads, so it runs in a read-only session, and at a cutoff it passes only what that date could see. A document with problems still exits 0. |
| `fill-model ID --input FILE` | Store each formula's exact value where the stored value differs, results flowing through dependent formulas; report `written` (key, stored, value, id). ID names a Model, an Entity (every feature about it, from the latest version of its inputs) or one feature Variable. A Variable with no value yet that the session may edit is filled in place and linked `depends_on` the input versions used; any other gets a new version carrying its `in_model` or `about` link, linked `updates` the old version and `depends_on` the input versions used. The payload gives `author_id`. A formula that cannot be evaluated fails the command before anything is written. |
| `values FEATURE [--entity ID] [--from DATE] [--to DATE] [--limit N] [--after VALUE_ID]` | Export every value of one feature (a key, for its current definition, or a definition's ID) with its evidence, one row per value, ordered by subject then date: `id`, `feature`, `key`, `entity_id`, `entity`, `date`, `value`, `units`, `period`, `text`, `updates` (the value it replaces, if any), `written`, `author` and `evidence`. `evidence` lists each passage quoted by a Finding the value `depends_on`, by a Finding that one depends on in turn (an inference cites nothing itself), or by the value itself: `record_id`, `basis`, `source_id`, `start_byte`, `end_byte`, `quote` and `source`, the cited Source's attributes. At most 1,000 rows a call; when `has_more` is true, pass the last row's `id` as `--after`. It is what a publisher needs to hand a feature on with every number tied to its passage. |
| `state [--entity ID] [--feature KEY ...] [--date DATE \| --from DATE --to DATE] [--limit N]` | Export feature values as change points. A feature value is a Variable `about` an Entity whose `feature` attribute names a definition; `--feature` names definitions by key (the current one) or ID, by default every current one, and Variables that only share a key are not read. For each Entity with any: a row at `--from` holding the latest version of every feature stamped by then, and a row at each later date up to `--to` on which a feature changed, each with `entity_id`, `entity`, `date`, `values` (key to value), `periods` (labels of the keys holding rows) and `stamps` (key to the date it last changed). Between rows the state is unchanged, so a daily series is a forward fill. `--date` gives one date; the default is the cutoff, or today. A subject has one standing value of a definition as of a date: a write that would leave a second is refused unless the new value is linked `updates` the one held, so a write sent twice does not leave two readings. |
| `feature-table --from DATE [--to DATE] [--every day\|weekday] [--feature KEY ...] [--subject ID ... \| --subjects-file FILE] --out FILE` | Write the daily feature table as CSV: one row per subject and date, every day or weekday from `--from` to `--to` (default: the cutoff, or today), with `subject_id`, `subject`, `date` and, for each feature in key order, `KEY` (its latest value dated on or before the date), `KEY_as_of` (when the value last changed), `KEY_checked` (when it was last read or confirmed) and `KEY_available` (the latest UTC availability of the supporting sources, blank when unknown). Empty cells are nulls or dates before the first value; booleans are `true`/`false` and lists are JSON. A value dated a day rests on what was published by the end of that day. Subjects default to every Entity with a value of the features. Prints `path`, `rows` and `columns`. |
| `ui [--port N] [--harness NAME] [--base FILE] [--empty] [--contact TEXT] [--no-open]` | Review features at `http://127.0.0.1:8765` until interrupted. Select a feature to see its definition and coverage, then a company to see dated readings and their evidence. The app writes nothing to the graph. On start it creates the workspace on first run. Given the [base layer](base-layer.md) with `--base`, a first run moves that file into place as the database and gives it a layer for your work; a research folder that already exists is refused. A small published layer given with `--base`, or found beside the database as `base.sqlite`, is attached or updated to. It also saves `--contact` for SEC.gov, and installs the bundled skills into the named harness's skills directory (`~/.claude/skills` for `claude-code`, `~/.agents/skills` for `codex`), replacing older copies, so feature runs find them. |
| `ingest TEXT_FILE --input FILE` | Capture extracted UTF-8 source text and its metadata. |
| `ingest --url URL --input FILE` | Fetch an HTML or plain-text page or a PDF, capture its text and record `url` and `retrieved_at`. A cutoff sees the page from the day it was fetched. |
| `source-text SOURCE_ID [--start-byte N] [--end-byte N]` | Read exact source text as a JSON string. |
| `cited-by SOURCE_ID [--start-byte N] [--end-byte N] [--limit N]` | List records citing any part of a source range. An end past the text means the end. |
| `locate SOURCE_ID QUOTE\|- [--limit N]` | Find exact byte ranges of a quotation for citations. |
| `chunk SOURCE_ID [--max-chars N]` | Split source text into searchable passages. |
| `search-documents QUERY [--source-id ID] [--about ID] [--limit N] [--max-tokens N]` | Return relevant excerpts with citations; repeat `--source-id` to scope to several sources, or give `--about` to search every Source about one record, such as a company. With neither, every document is searched: by embedding through the database's index when `index-vectors` built one, or in a database of up to 25,000 embedded passages where every passage has one; otherwise by words, which covers only layers with a keyword index. In a folder on a catalog, the service is asked as well when it says it answers a search that names no company. |
| `index-vectors [--rebuild] [--train-vectors N] [--fetch [--address URL]]` | Build the index a search of every document reads when the database holds more than 25,000 embeddings, in a folder beside it (`research.vectors`), or add to it the passages embedded since. It trains on a sample of the embeddings, 50 a cluster unless `--train-vectors` says fewer, and trains again by itself once half or more of the embeddings arrived after the last training; `--rebuild` trains now. Needs Faiss and NumPy: `pip install "stated[index]"`. A smaller database needs no index, and the command says so. With `--fetch` it downloads the index published for the base layer instead of building one, then adds the passages embedded since: for a database started from the full base. Progress goes to the error stream. |
| `set-context SOURCE_ID --input FILE` | Set the document title, summary and provenance. |
| `get-context SOURCE_ID` | Read the document context. |

## Read one filing

By default `run-features` searches the newest matching document at each
cutoff and reads it with Claude Haiku 5.5, low effort and tools off. Use
`--reading group` for related numbers, `--reading pair` for a comparison or `--reading session` for a tool-using
agent that can search across documents. Choosing `--harness codex` selects
a session. The former `single` mode has been removed. Drop that flag to
use the new reader. Changing readers leaves completed dates in place.

After defining and scheduling a feature, start with a few dates. For example,
with the [uninsured share definition](features.md#building-the-history) and
a file of bank Entity IDs, run the following command.

```bash
stated run-features uninsured_share --subjects-file banks.txt \
  --form 10-K --form 10-Q --ask "How much of deposits is uninsured?" \
  --max-age-months 6 --max-sessions 5 --workers 2
stated values uninsured_share
```

- **Search** uses the first paragraph of each definition. Supply `--ask`
  once or more to search for specific questions instead. The [hybrid search](python-api.md)
  selects up to 16 source chunks per question. The base service logs search
  questions for documents it holds. The client reads the filing text too.
- **Providers** receive the data they process. Set `OPENROUTER_API_KEY` for
  long filings. OpenRouter receives the question and up to 64 candidates
  with headers for `cohere/rerank-5-fast` unless `STATED_RERANKER_MODEL`
  overrides the model. `STATED_RERANKER=0` disables search for both filing and pair readings. Large local
  filings need matching passage embeddings. If missing, run `stated chunk
  SOURCE_ID` with the embedding key set. This replaces the passage index
  for that source and sends text to the embedding provider. Claude Code
  receives the definition and selected excerpts.
- **Review** the answers, including unknowns. An empty search records an unknown for
  a scalar. A set or pair with missing evidence stays pending. A provider error or a repeatedly invalid
  answer leaves that date pending, stops that subject and gives a nonzero exit
  status. Inspect `failed` in the JSON summary. Fix the cause and rerun the
  same command to resume. A planned stop at `--max-sessions` is successful.
  The `usage` field covers reader calls. Embeddings and ranking are billed separately.

In Python, pass `harness=ClaudeCode()` to `run_features`. For Codex pass
`harness=Codex(), reading="session"`.
Use `filing_search=FilingSearch(...)` to supply your own providers. The
[pilot](examples/inventory/efficiency.md#scheduled-pilot) measures cost and repeatability.

## Limit the passages in a single reading

Use `--passages 8` or `run_features(..., passage_limit=8)`
to send at most eight passages per feature. With multiple `--ask` questions the
limit is split equally, with any extra passages going to the first questions.
Identical ranges appear once in document order. The limit must be an
integer from 1 to 30 and allow at least one passage per question. The
default total is 30. A smaller allowance can also reduce the number of
chunks considered for inclusion in each segment.

A smaller excerpt can miss evidence. Compare values, citations and usage on
a sample in separate fresh databases before choosing a limit. Changing it
does not reopen completed dates. See the [pay ratio trial](examples/pay-ratio/).

## Read related numbers together

Use `--reading group` or `run_features(..., reading="group")` when several
scheduled numeric features share a filing and reporting period. For example,
after defining and scheduling two annual features, run

```bash
stated run-features sales inventory --subjects-file companies.txt --form 10-K \
  --reading group --ask "Annual net sales and total inventory at fiscal year end"
```

Each subject and cutoff gets one shared excerpt and one request for the
pending numbers, with one retry if validation fails. Ask for the same period
label in each definition. Each non-null answer must cite its own supporting
passages. The group is checked before writing any of the answers. Use
separate readings when the fields need different documents or periods.

## Compare the two newest documents

Use `--reading pair --form "DEF 14A" --passages 16` to compare two proxies
in one request with tools off. The Python equivalent is
`run_features(..., reading="pair", forms=["DEF 14A"], passage_limit=16)`.
The two newest matching Sources visible at the cutoff share the budget
(default 30, maximum 30). Each gets half, with an odd passage going to
the newest. Each search question needs at least one passage per document.
For two questions and 16 passages, each search gets four per document.

Stated records an unknown without a request if fewer than two Sources
qualify. An unreadable excerpt leaves the date pending. A non-null value
must cite numbered passages from both Sources. A new pair gets fresh
citations even when the value repeats. With no new matching document,
the usual confirmation and expiry rules apply.

Use a separate scalar feature definition that specifies what to compare.
The Sources follow `sources_about` order by publication day. They could
cover the same fiscal year or skip a year. Specify any required period
checks in the instructions. Use a session for comparisons that require
choosing among more filings. Sets, redactions and `--max-age-months`
are unavailable in pair mode. Keep the same options when resuming.

## Limit the age of a single reading

Use `--form "DEF 14A" --max-age-months 15` when a feature depends only on the latest proxy in the previous 15 months. The equivalent Python arguments to `run_features` are `forms=["DEF 14A"], max_age_months=15`. The limit must be a positive integer and applies to every feature in that run. Keep the same options when resuming.

A document qualifies if its UTC publication day is **after** the cutoff minus that many calendar months and no later than the cutoff. Subtracting months clips the day to the last day of the earlier month when needed. For example, a March 31, 2026 filing still qualifies on June 30, 2027. It drops out on July 1. Stated computes this expiry in place of a model-supplied date, carries it through checks and writes an unknown at the first scheduled cutoff outside the window, unless a newer filing qualifies. Expired documents require no search or model call. A set loses its standing members when its evidence expires.

Use a full session for readings that reconcile several documents or have different windows for different inputs.

## Measure a feature run

`run-features` includes `elapsed_seconds` and `usage` in its JSON summary.
The elapsed time covers the runner, including waits, writes and derivation.
`usage.call_seconds` sums time inside harness invocations, which can overlap
across workers. Both use a monotonic clock. A resume measures only the new work.
The Python result exposes the same fields on `FeatureRun`.

Each session result on stderr includes a `calls` array. One entry represents
one harness invocation, which can take several model turns. A shared session
counts once. Single readings count each feature request and each retry.
Automatic confirmations and single readings with no matching document use
zero calls. Check `done` and `remaining` separately. A call can return
successfully and still leave a reading unfinished.

- `usage.calls` counts all attempts, including `usage_limits` and `failed_calls`.
  Individual calls give `seconds` and an `outcome` of `ok`, `limited` or `failed`.
- For Claude Code, `input_tokens`, `cache_creation_input_tokens`,
  `cache_read_input_tokens` and `output_tokens` come from the final result's
  `usage`. They are separate counts. `models` lists the reported model names.
  `num_turns` and `total_cost_usd` are Claude Code's own figures. The cost
  estimate does not establish what a subscription was charged or include
  separate retrieval providers.
- A missing counter makes that total `null`. The other calls retain their
  individual figures. Codex and custom harnesses report timings only.
  A run without calls has zero totals. Stated stores none of this in the graph.

See the [three-proxy comparison](examples/oil-and-gas/#measure-reading-time-and-tokens)
for a small live benchmark with Claude Haiku 5.5.

## Write payloads

`--input` accepts a UTF-8 JSON file or `-` to read stdin. For records, supply `text`, `author_id` and optional `attributes` and `citations`. For `link`, supply `author_id` and optional `explanation`. For `update-link`, also supply `from_id`, `to_id` and `relation`. A link with the same ends and relation as an existing link is refused, and the error names that link; patch it instead.

For `contribute`, supply `author_id`, a `records` list and a `links` list. Each record has a caller-chosen `ref` plus `kind`, `text` and optional `attributes` and `citations`; each link has `from_id`, `to_id`, `relation` and optional `explanation`, where either end can be a new record's `ref` or an existing record ID. In record `text` and link `explanation`, `{ref:NAME}` is replaced by the ID of the record contributed as `NAME`; a placeholder naming no record in the call is an error, and attributes are stored verbatim. Other writes refuse `{ref:...}` placeholders. The output maps each `ref` to its created record and lists the created links.

For `ingest`, supply `description`, `author_id` and optional `attributes`; the separate text file is read without newline or Unicode normalization. Ingestion refuses text identical to an existing Source's and names that Source; pass `"allow_duplicate": true` to create another. It does not chunk automatically. With `--url` the command downloads the page itself (following redirects, up to 50 MB), so an agent needs no download tool: an HTML page is reduced to the text a reader sees, one block per line with table cells separated by ` | `, and scripts, styles and inline-XBRL headers dropped; a plain-text page is stored as served; a PDF, recognised by its first bytes whatever the server calls it, is reduced to its text page by page with a form feed between pages, using the `pypdf` package from the `cli` extra. A PDF given as `TEXT_FILE` is read the same way. A scanned PDF has no text and is refused, as is one protected by a password; OCR is not done. The final address and the UTC retrieval time are added to the Source's attributes as `url` and `retrieved_at` unless the metadata sets them. Other types are refused. SEC.gov refuses requests without a contact, so fetching from it needs a name and email in `STATED_CONTACT` or in `contact.txt` beside the database (`stated ui --contact "Your Name you@example.com"` writes that file); the contact is sent as the User-Agent to SEC.gov and to no other site. `STATED_FETCH=0` turns `--url` off. When `OPENROUTER_API_KEY` is set, `ingest` also gives the new Source a model-written document title and one-sentence summary; there is nothing to request. If that model call fails, the Source is still ingested, the command succeeds, and a `{"warning": "..."}` line on stderr names the Source without context. For `set-context`, supply `title`, `summary`, `author_id` and optional `provenance`.

Updates replace complete contents: omitted attributes/provenance become `{}`, and an omitted link explanation becomes empty. Preserve metadata you intend to keep. For `patch`, supply `author_id` and any of `text`, `attributes` (keys to set), `remove` (keys to delete) and `citations`; unnamed attributes are kept. Each command uses the existing store operation and its transaction semantics; a series of commands is not one transaction. After an interrupted create or ingestion, check whether it committed before retrying.

Records and links report their `layer`. Writes go to the workspace's own layer; a record or link in an attached read-only layer cannot be edited, and the error says so: add your own record or link that points at it instead. Your records and links may point at attached records in either direction.

`attach-layer` verifies the file's manifest hash, then copies its rows into the workspace in one transaction, or updates the attached layer in place when a newer version of it is attached: records keep their identity across versions, so your links and citations to them stay valid. The output counts records and links added, updated and removed, and `review` lists what your own layer should reassess: `changed_linked_records`, attached records you link to whose contents changed; `retired_linked_records`, those now marked `superseded` or `retracted`; and `removed_upstream_but_linked`, records the new version dropped that stay in the workspace because you still link to or cite them. A version that withdraws a Source's text removes the text and everything derived from it; one that changes a Source's text is refused, since source text is fixed. Attaching the same version again changes nothing.

`pull` reads the list of versions at the base layer's address, then downloads each change file published since the version the workspace holds and adds it: new companies and documents, plus published feature values, relationships and evidence. The first update with readings can leave the filing day unchanged. It checks each download against the hash the list gives, removes nothing, and leaves your own layer as it is. It prints the version held before and after, and what each change file added; with nothing newer, it changes nothing. `--from ADDRESS` reads another publisher's list, for a layer of your own that you publish the same way. It is refused in a feature session, which reads only what the graph holds.

By default `export-layer` copies the workspace's own records, links, source text, passages and document context verbatim into a new Stated database whose single layer is sealed and carries the version label, a content hash and the export time, so every read command works on the published file. A Source whose attributes hold `"redistributable": false` is published without its text, passages or context; the file records its text hash instead.

To share your own research with a colleague, use a dedicated builder workspace whose own layer contains only the work to share. Use `layers` to find the attached base's name. References outside the builder's own layer are refused unless you declare that base:

```bash
stated --db builder.sqlite export-layer custom.sqlite --version 1 --base-layer base
stated --db research.sqlite attach-layer custom.sqlite
```

This second command runs in the reader's workspace with the corresponding base already installed. A dependent file is for attachment only, not for opening with `ui --base` or `init`. Your export carries its citations, including the quoted excerpts, but not the base documents. It can reference Entities and redistributable documents in one published base. A catalog or newer full base works if it matches the referenced identities and document hashes. Update the base first when a custom change needs a new filing. A missing or mismatched dependency leaves the workspace unchanged.

Feature values and set members bring the definitions they name, including their schedules, formulas and the definitions they replace. Unrelated definitions and separate confirmation checks are not exported. Full files and change files include these definitions in the content hash. Attachment reuses an identical definition and refuses a conflicting ID or a second line of definitions for the same key without changing the workspace. Re-export older files that contain values but lack their definitions from the original workspace. Files with no feature values or members keep their existing hashes.

Record searches return at most 10 hits by default. Connections cover both directions by default, return up to 100 links, and report `has_more`. `list` and `links` return up to 100 records or links with `has_more`; continue with `--after` and the last ID. These limits have a maximum of 1,000. The [research skill](../stated/skills/stated-research/SKILL.md) explains how to use these operations during an investigation.

## Serving a database

`stated --db FILE serve` answers reads of a database over HTTP, for a research folder that does not hold its documents. It serves any Stated database; the one it is made for is the [base layer](base-layer.md). It listens on this machine only unless `--host` names another address, writes nothing to the database and has no accounts or keys.

| Request | Returns |
| --- | --- |
| `GET /v1` | The layers served with their versions, the embedding model, and `search_everything`: whether a search may name no company, which a database of more than 25,000 embeddings answers only once `index-vectors` has built its index. |
| `GET /v1/companies?cik=CIK` or `?q=WORDS` | Entities by an exact `cik` attribute, or by words of their name. |
| `GET /v1/companies/ID/filings` | The Sources about a company, newest first, as records without their text. `since=DATE` keeps those published after it; `limit` is up to 1000, and `has_more` reports more. |
| `GET /v1/filings/ID/text` | A Source's text, or the bytes from `start` to `end`, with `bytes` and `sha256` of the whole text. |
| `GET /v1/search?q=QUESTION&company=ID` | The passages nearest the question inside one company's documents, or inside named ones with `filing=ID`, repeated. With neither, among every document, when `search_everything` is true. With `between=N`, also the passages lying between hits fewer than N apart, which cutting excerpts needs. |

Every request takes `as_of=DATE` and is answered as a reader on that date would be: a filing published later is not found by any of them. A search returns the first-stage candidates, chosen as a local `search-documents` chooses them; the caller scores them and cuts excerpts. Embedding the question uses the server's `OPENAI_API_KEY` or `OPENROUTER_API_KEY`.

With `--log FILE`, each search is appended to the file as one JSON object: when it was made, its cutoff, the company or filings searched, the question, and how many passages came back. It records nothing about who asked. Without `--log`, no search is kept. Anyone running a service for others should tell them their questions are logged.

### Running it on a server

[`deploy/setup-server.sh`](../deploy/setup-server.sh) sets up an Ubuntu 24.04 machine to serve a base file: a SQLite new enough for Stated, Stated itself, the service under systemd listening on the machine only, a daily `stated pull`, a firewall, and, given a name, Caddy answering for it over HTTPS. Run it as root; it can be run again.

```bash
STATED_REF=<commit> STATED_BASE_URL=https://data.statedlabs.com/base/base-<version>.sqlite.zst STATED_DOMAIN=<name> sh setup-server.sh
```

The machine needs room for the unpacked base, about 40 GB. Searches need a key to embed each question: put `OPENAI_API_KEY` in `/etc/stated.env` and restart the service. Searches are logged to `/srv/stated/queries.jsonl`.

### Reading text from a service

A research folder started from a catalog knows each document without holding its text: a catalog keeps a Source's record, its text's hash and its length. `source-text`, `locate` and citations read that text from a service: the base layer's own, or the one `STATED_SERVICE` names, such as `http://127.0.0.1:8766`; `STATED_SERVICE=0` asks none. A Source a publisher withheld from an ordinary layer is never asked of a service. Each text is checked against the hash the folder holds, and one that does not match is refused. The folder's own cutoff is applied first, so nothing is asked for a document a session cannot see.

Fetched text is kept in `text-cache` beside the database, one file a document, up to `STATED_TEXT_CACHE_MB` megabytes (default 1000). Past that, the texts read least recently are removed and fetched again when wanted. A citation records the Source and a byte range, not a copy in the cache, so it stays when the text is removed: `cited-by` still finds it, and the quote kept with the citation is unchanged.

`search-documents` covers such documents too. For the ones whose text the folder does not hold, the service makes the first stage of the search, inside the named documents or the company's, and returns its candidates with the passages between them; they join the candidates from documents held in the folder, and scoring and cutting excerpts happen in the folder as for any search. The question goes to the service, which may log it. A passage returned for a document the folder does not show at its cutoff is dropped. Excerpts from a service are shown as it sent them; a citation is always resolved against the document's whole text, which is checked against its hash. With `STATED_SERVICE=0`, a search covers only documents held in the folder.

Listing a company's documents never asks a service: it uses the records the folder holds.

## Citations

`locate SOURCE_ID QUOTE` returns the exact, nonoverlapping occurrences of a quotation in source order, each with `source_id`, `start_byte`, `end_byte` and `text`. Matching is exact: whitespace, line endings, quotation marks and Unicode forms must match the source, so copy the quote from `source-text` or `search-documents` output. Pass `-` as QUOTE to read it from stdin, which avoids shell quoting; one final newline, such as the one a heredoc adds, is removed. An empty array means no exact match. At most 10 matches are returned by default (maximum 1,000); lengthen the quote when several occurrences are ambiguous. A write whose citation fails names it, for example `records[1] (ref 'f2'): citations[0]: ...`. When the source holds the quote with different spacing, line breaks, dashes or quotation marks, the error shows that exact source text and its `start_byte`; copy it into the quote.

To cite while writing, add `citations` to a `create` or `update` payload, each `{"source_id": ..., "quote": ...}` or `{"source_id": ..., "start_byte": ..., "end_byte": ...}`. The [Python API guide](python-api.md#cite-evidence) describes how quotes are resolved and linked.

## Document search

Configure `OPENROUTER_API_KEY` in the calling environment once; the CLI does not load `.env` files. The agent supplies a research question and optional source scope:

```bash
stated search-documents "Could customer project delays affect revenue timing?"
```

This runs the existing BM25 → reranking → score transformation → RSE pipeline automatically. Only selected excerpts are returned, each with `source_id`, `start_byte`, `end_byte`, original `text`, optional `document_context` and `token_count`. Candidate passages and internal scores are not dumped into the agent's context. Empty results mean no excerpts met the search and selection constraints; provider errors remain errors.

Defaults select up to five excerpts within a total 6,000-token budget (2,000 per excerpt), using Voyage rerank-2.5 and the existing RSE defaults. Optional `--limit` and `--max-tokens` control output size. The budget counts source text plus document headers in the configured encoding; JSON metadata and the rest of the agent's prompt are additional.

Deployment settings can override `STATED_RERANKER_MODEL` with `typesafe/jev-1.13`, `cohere/rerank-4-pro`, `cohere/rerank-5-fast` or `voyageai/rerank-2.5`, and `STATED_TOKEN_ENCODING` with a tiktoken encoding (default `cl100k_base`). `STATED_RERANKER=0` turns scoring off: nothing is sent to the reranker, `search-documents` is refused with a message saying to read the document with `source-text` and find passages with `locate`, and a feature run started with it tells each session so. It suits a feature whose sessions read a few known documents whole. Every feature run's prompt also tells the session to run each command as `stated ...` by itself, since a headless run allows no other shell command, and to read a long filing in parts: `locate` for where words stand, then `source-text` with `--start-byte` and `--end-byte`, at most 20,000 bytes at a time. It also says that every document listed is about the subject and was public by the cutoff, whatever name or date it carries: sessions otherwise set aside the filings of a company listed under a former name, or a release dated the day after it was filed. When the subject's latest visible document carries a `company` attribute that differs from the Entity's name, the prompt gives both names as one subject. These are setup choices, not decisions the research agent needs to make for each query. Token counts refer to that encoding; select one appropriate to the consuming model. Tokenizer data may download on first use. Searches send the query, candidate text and document context to OpenRouter. `ingest` sends the first ~6,000 words of each new document to OpenRouter's chat model for its document context: `openai/gpt-6-luna` with `low` reasoning effort by default. Deployment settings can override these with `STATED_CONTEXT_MODEL` and `STATED_CONTEXT_REASONING`. The [Python API guide](python-api.md#retrieve-evidence) explains the underlying retrieval contract.
