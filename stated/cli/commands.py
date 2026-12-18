"""A JSON command-line interface to the existing record store."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import sys

from ..agents.answers import check_answer
from ..retrieval.context import OpenRouterContextWriter, write_document_context
from ..api.fetch import contact, fetch_page, pdf_text
from ..storage.store import RecordStore
from ..retrieval.embedding import embed_source, embedder_from_environment
from ..retrieval.reranking import OpenRouterReranker, reranker_off
from ..retrieval import retrieve


def _where_item(text):
    """KEY=VALUE, with VALUE read as JSON when it is valid JSON and as a string otherwise."""
    key, separator, raw = text.partition("=")
    if not separator or not key:
        raise argparse.ArgumentTypeError("use KEY=VALUE")
    try:
        return key, json.loads(raw)
    except ValueError:
        return key, raw


_QUICK_HELP = {
    "examples": "Calculate features or try a factor with the included data.",
    "demo": "Inspect a dated feature and its evidence offline.",
    "init": "Create a workspace. Use --catalog for the SEC filing catalog.",
    "list": "Find company IDs with --kind Entity.",
    "ingest": "Add your own dated document.",
    "define-feature": "Describe a measurement and its value type.",
    "schedule-feature": "Choose dates for a feature.",
    "pending": "Preview the work for selected subjects.",
    "run-features": "Search the latest filing at each cutoff and record cited values.",
    "derive-features": "Calculate features defined by formulas.",
    "feature-table": "Export dated values and their availability times to CSV.",
    "values": "Inspect readings and the passages behind them.",
    "ui": "Open the local app to review evidence.",
}


def _parser(*, full=False):
    parser = argparse.ArgumentParser(
        prog="stated", description="Build point-in-time features from filings and other dated documents.",
        epilog="Run stated COMMAND --help for options." if full else
               "Run stated COMMAND --help for options or stated --help-all for the full command list.")
    parser.add_argument("--help-all", action="help", help="Show every command and exit.")
    parser.add_argument("--db", default=os.environ.get("STATED_DB"),
                        help="Database file (default: $STATED_DB, else research.sqlite; ui also looks in ~/Stated)")
    parser.add_argument("--as-of", default=os.environ.get("STATED_AS_OF") or None, metavar="DATE",
                        help="Read as a reader on this date could have: only sources published by then, and records "
                             "whose evidence or stamp is by then; writes are stamped with it, and Findings, Models and Variables "
                             "are written only with it (default: $STATED_AS_OF).")
    parser.add_argument("--read-only", action="store_true", default=os.environ.get("STATED_READ_ONLY") == "1",
                        help="Only search and read: every command that writes is refused, and the database is opened "
                             "so that nothing can write to it (default: on when $STATED_READ_ONLY is 1).")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND",
                                     title="all commands" if full else "working with features")

    def command(name, method, description, *arguments, payload=None):
        summary = description if full else _QUICK_HELP.get(name)
        sub = commands.add_parser(name, description=description, **({"help": summary} if summary else {}))
        sub.set_defaults(method=method)
        for argument in arguments:
            sub.add_argument(argument)
        if payload:
            sub.add_argument("--input", required=True, metavar="FILE",
                             help=f"JSON object: {payload}. Use - for stdin.")
        return sub

    record = "text, author_id, optional attributes"
    doctor = command("doctor", "doctor", "Check this installation and the UI workspace without contacting any service.")
    doctor.add_argument("--json", action="store_true", help="Print the checks as one JSON object.")
    from ..examples import add_arguments
    add_arguments(command("examples", "examples", "Run offline examples without a research folder or credentials."))
    demo = command("demo", "demo", "Open the bundled Skyworks example offline, without a harness.")
    demo.add_argument("--folder", type=Path, default=Path.home() / "Stated-demo",
                      help="Separate demo folder (default: ~/Stated-demo). Ignores STATED_DB.")
    demo.add_argument("--prepare-only", action="store_true", help="Create the example and print its path without starting the app.")
    demo.add_argument("--port", type=int, default=8765)
    demo.add_argument("--no-open", dest="open_browser", action="store_false")
    init = command("init", None, "Create or open a research database. Run on a published layer file, it makes "
                   "that file a workspace built on the layer.")
    init.add_argument("--layer", default="workspace",
                      help="Name of the workspace's own layer when creating the database (default: workspace).")
    init.add_argument("--catalog", action="store_true",
                      help="Create the database from the base layer's catalog: every covered company and filing by "
                           "record, with the text read from the base layer's service, which logs the questions searched.")
    command("layers", "layers", "List the workspace's own layer and any attached layers.")
    export = command("export-layer", "export_layer",
                     "Publish the workspace's own layer as a new database file that other workspaces can attach.",
                     "path")
    export.add_argument("--version", required=True, help="Version label recorded in the file, such as 2026.09.30.")
    export.add_argument("--base-layer", help="Allow references to companies and documents in this attached layer.")
    command("attach-layer", "attach_layer",
            "Attach a published layer file read-only, or update an attached layer to the file's version.", "path")
    pull = command("pull", "pull_layer", "Bring the base layer to its latest published version: download what "
                   "has been added since the version held and add it. Your own layer is not touched.")
    pull.add_argument("--from", dest="address", metavar="ADDRESS",
                      help="Where the layer's versions are listed (default: the base layer's address).")
    command("create", "create", "Create an Entity, Source, Finding, Model or Variable.",
            "kind", payload=record)
    command("get", "read", "Read a current record.", "record_id")
    command("update", "update", "Replace a record's text and attributes in full.",
            "record_id", payload=record)
    command("patch", "patch", "Change text or some top-level attributes, keeping the rest.", "record_id",
            payload="author_id, optional text, attributes (keys to set), remove (keys to delete), citations")
    search = command("search", "search_records", "Search record text; any query word can match.", "query")
    search.add_argument("--full", action="store_true", help="Return complete records instead of previews.")
    search.add_argument("--kind")
    search.add_argument("--limit", type=int, default=10)
    command("contribute", "contribute", "Create records and links in one transaction; links can name new records by ref.",
            payload="author_id, records [{ref, kind, text, optional attributes and citations}], "
                    "links [{from_id, to_id, relation, optional explanation}]")
    command("link", "create_link", "Connect two records with a named relationship.",
            "from_id", "to_id", "relation", payload="author_id, optional explanation")
    command("get-link", "read_link", "Read a current link.", "link_id")
    command("merge", "merge", "Fold a duplicate record into the one kept: move its links, retire it as superseded.",
            "keep_id", "duplicate_id", payload="author_id")
    command("patch-link", "patch_link", "Change some of a link's fields, keeping the rest.", "link_id",
            payload="author_id, optional from_id, to_id, relation, explanation")
    command("update-link", "update_link", "Replace a link's endpoints, relation and explanation.",
            "link_id", payload="from_id, to_id, relation, author_id, optional explanation")
    connections = command("connections", "connections",
                          "Read one-hop links, each with a preview of the record at its other end.", "record_id")
    connections.add_argument("--full", action="store_true", help="Return complete records instead of previews.")
    connections.add_argument("--direction", choices=("both", "in", "out"), default="both")
    connections.add_argument("--relation")
    connections.add_argument("--limit", type=int, default=100)
    sources = command("sources", "sources_about",
                      "List the Sources about a record, newest publication first.", "record_id")
    sources.add_argument("--full", action="store_true", help="Return complete records instead of previews.")
    sources.add_argument("--since", metavar="DATE", help="Only Sources published after this date.")
    sources.add_argument("--form", dest="forms", action="append", default=[], metavar="FORM",
                         help="Match any named form or item. Repeat for more.")
    sources.add_argument("--item", dest="items", action="append", default=[], metavar="ITEM",
                         help="Match any named form or item. Repeat for more.")
    sources.add_argument("--limit", type=int, default=20)
    sources.add_argument("--offset", type=int, default=0, help="Skip this many matching documents.")
    walk = command("expand", "expand", "Walk links from seed records, one or two hops, reporting each record's path.")
    walk.add_argument("seed_ids", nargs="+", metavar="SEED_ID")
    walk.add_argument("--depth", type=int, choices=(1, 2), default=1)
    walk.add_argument("--direction", choices=("both", "in", "out"), default="both")
    walk.add_argument("--relation", dest="relations", action="append", help="Follow only this relation; repeatable.")
    walk.add_argument("--limit", type=int, default=100, help="Maximum records reached beyond the seeds.")
    walk.add_argument("--per-record", dest="per_record_limit", type=int, default=50,
                      help="Maximum links followed from any one record.")
    walk.add_argument("--full", action="store_true", help="Return complete records instead of previews.")
    command("relations", "relation_usage", "Count links by relation and the record kinds they connect.")
    held = command("relationships", "relationships", "List the relationships standing for an Entity as of the "
                   "cutoff: those it is the subject of and those linked `with` it.", "entity_id")
    held.add_argument("--kind", help="Only relationships of this kind, such as customer.")
    held.add_argument("--limit", type=int, default=200)
    check = command("check-model", "check_model",
                    "Evaluate each formula from stored values and compare: a Model's outputs, an Entity's features, "
                    "or one feature Variable against what it depends on.", "model_id")
    check.add_argument("--tolerance", type=float, default=1e-4,
                       help="Relative difference allowed between a stored value and its formula (default 1e-4).")
    command("check-answer", "check_answer",
            "Check an answer document against the graph and its documents: its sources, quotes and every charted "
            "figure. It only reads.", payload="an answer document: title, body, optional sources and blocks")
    command("fill-model", "fill_model",
            "Store each formula's exact value where the stored value differs, for a Model, an Entity's features "
            "or one feature Variable; a changed value becomes a new version.", "model_id", payload="author_id")
    state = command("state", "state_rows",
                    "Export feature values (Variables about an Entity) as change points: one row per Entity and "
                    "date on which a feature changed, holding the latest version of every feature by then.")
    state.add_argument("--entity", dest="entity_id", help="Only this Entity.")
    state.add_argument("--feature", dest="features", action="append", metavar="KEY", help="Only this feature; repeatable.")
    state.add_argument("--date", metavar="DATE", help="The state on one date (default: the cutoff, or today).")
    state.add_argument("--from", dest="start", metavar="DATE", help="A row at this date, then one at each change up to --to.")
    state.add_argument("--to", dest="end", metavar="DATE", help="Default: the cutoff, or today.")
    state.add_argument("--limit", type=int, default=1000)
    definition = "author_id, instructions, type (number, count, boolean, category or date), optional units, min, max, " \
                 "categories (for a category) and formula (for a derived feature)"
    command("define-feature", "define_feature",
            "Define a feature: the instructions an agent follows for one value of a subject as of a date, and the "
            "value's type. New instructions for a defined key name the current definition in replaces.",
            payload="key, " + definition + ", replaces")
    command("update-feature", "update_feature", "Rewrite a feature definition that no value names yet.",
            "feature_id", payload=definition)
    command("feature", "read_feature", "Read a feature definition by ID, or the current one for a key.", "feature")
    command("schedule-feature", "schedule_feature",
            "Set the dates a value of a feature is due for each subject, or clear them with every null.", "feature",
            payload="every (day, weekday, week, month, quarter or null), start (a date)")
    exported = command("values", "feature_values",
                       "Export every value of one feature with its evidence, one row per value: subject, date, value, "
                       "period, text and each quoted passage with its Source's attributes.", "feature")
    exported.add_argument("--entity", dest="entity_id", help="Only this Entity.")
    exported.add_argument("--from", dest="start", metavar="DATE", help="Only values dated on or after this.")
    exported.add_argument("--to", dest="end", metavar="DATE", help="Only values dated on or before this.")
    exported.add_argument("--limit", type=int, default=1000)
    exported.add_argument("--after", metavar="VALUE_ID", help="Continue after this value, the last of the page before.")
    todo = command("pending", "pending_work",
                   "List the scheduled dates on which a subject has neither a value of the feature nor a check.", "feature")
    todo.add_argument("--subject", dest="subject_ids", action="append", default=[], metavar="ENTITY_ID",
                      help="A subject to list; repeatable.")
    todo.add_argument("--subjects-file", metavar="FILE", help="A file of Entity IDs, one per line.")
    todo.add_argument("--from", dest="start", metavar="DATE", help="Default: the schedule's start.")
    todo.add_argument("--to", dest="end", metavar="DATE", help="Default: the cutoff, or today.")
    todo.add_argument("--limit", type=int, default=1000)
    runner = command("run-features", "run_features",
                     "Read the latest matching filing at each cutoff using Haiku 5.5. "
                     "Each subject runs in date order. Unchanged evidence can be confirmed without a call.")
    runner.add_argument("features", nargs="+", metavar="FEATURE")
    runner.add_argument("--every-date", dest="skip_unchanged", action="store_false",
                        help="Run a session even when no new document about the subject has been published.")
    runner.add_argument("--form", dest="forms", action="append", default=[], metavar="FORM",
                        help="Count only documents of this form as new, such as 10-Q; repeat for more. With "
                             "--item, a document of either kind counts.")
    runner.add_argument("--item", dest="items", action="append", default=[], metavar="ITEM",
                        help="Count only documents reporting this item as new, such as 2.02 for an 8-K with "
                             "results; repeat for more.")
    runner.add_argument("--subject", dest="subject_ids", action="append", default=[], metavar="ENTITY_ID")
    runner.add_argument("--subjects-file", metavar="FILE", help="A file of Entity IDs, one per line.")
    runner.add_argument("--from", dest="start", metavar="DATE")
    runner.add_argument("--to", dest="end", metavar="DATE")
    runner.add_argument("--workers", type=int, default=1, help="Subjects run at once (default 1).")
    runner.add_argument("--max-sessions", type=int, help="Stop after this many sessions.")
    runner.add_argument("--session-minutes", type=float, default=20, help="Each session is stopped after this long.")
    runner.add_argument("--author", dest="author_id", help="author_id for what the sessions write "
                                                           "(default: feature-run/HARNESS).")
    runner.add_argument("--reading", choices=["filing", "pair", "group", "session"],
                        help="Filing is the default. For long filings the question and selected passages go to "
                             "OpenRouter for ranking. Use group for related numbers, pair to compare filings or "
                             "session for a full agent session (automatic with --harness codex).")
    runner.add_argument("--max-age-months", type=int, metavar="N",
                        help="With filing, count only documents published in the trailing N calendar "
                             "months. Stated calculates expiry and skips the model for older evidence.")
    runner.add_argument("--passages", dest="passage_limit", type=int, metavar="N",
                        help="With filing or pair, give the model at most N passages per feature, split "
                             "across documents and questions. Up to 30, at least one per question per document.")
    runner.add_argument("--ask", dest="questions", action="append", default=[], metavar="QUESTION",
                        help="With filing or pair, search each document for this question. Repeat for more. "
                             "The passages found make the excerpt. Default: the start of the instructions.")
    runner.add_argument("--harness", default="claude-code", choices=["claude-code", "codex"])
    runner.add_argument("--model", help="With --harness codex: the model to pass to codex exec.")
    runner.add_argument("--effort", dest="reasoning_effort", help="With --harness codex: the model_reasoning_effort.")
    deriving = command("derive-features", "derive_features",
                       "Compute each subject's derived features at every date an input changed, in date order; "
                       "run-features does this after each subject's sessions.")
    deriving.add_argument("--subject", dest="subject_ids", action="append", default=[], metavar="ENTITY_ID")
    deriving.add_argument("--subjects-file", metavar="FILE", help="A file of Entity IDs, one per line.")
    deriving.add_argument("--from", dest="start", metavar="DATE")
    deriving.add_argument("--to", dest="end", metavar="DATE")
    deriving.add_argument("--author", dest="author_id", default="derive-features",
                          help="author_id for the values written (default: derive-features).")
    table = command("feature-table", "feature_table",
                    "Write the daily feature table as CSV: one row per subject and date, each feature's latest value "
                    "dated by then, when it changed, when it was checked and when its evidence became available (UTC).")
    table.add_argument("--feature", dest="features", action="append", metavar="KEY",
                       help="A feature by key or definition ID; repeatable (default: every current definition).")
    table.add_argument("--subject", dest="subject_ids", action="append", metavar="ENTITY_ID")
    table.add_argument("--subjects-file", metavar="FILE", help="A file of Entity IDs, one per line.")
    table.add_argument("--from", dest="start", metavar="DATE", required=True)
    table.add_argument("--to", dest="end", metavar="DATE", help="Default: the cutoff, or today.")
    table.add_argument("--every", choices=("day", "weekday"), default="day")
    table.add_argument("--out", required=True, metavar="FILE", help="The CSV file to write.")
    listed = command("members", "member_table",
                     "Write the members of a feature's set as CSV: one row for each subject, member and date a "
                     "member was written, changed or ended.", "feature")
    listed.add_argument("--entity", dest="entity_id", help="Only this subject.")
    listed.add_argument("--from", dest="start", metavar="DATE", help="Only rows dated on or after this.")
    listed.add_argument("--to", dest="end", metavar="DATE", help="Only rows dated on or before this.")
    listed.add_argument("--out", required=True, metavar="FILE", help="The CSV file to write.")
    command("confirm", "confirm_value",
            "Record that a feature's latest value about its subject still holds on this date, instead of "
            "writing it again.", "value_id", payload="author_id, optional expires (a date)")
    features = command("features", "list_features", "List the current feature definitions by key.")
    features.add_argument("--replaced", action="store_true", help="Include definitions that were replaced.")
    imported = command("import-feature", "import_feature", "Load a typed feature from a dated table Source.",
                       "feature", "source_id", payload="author_id, identity, period, value, units, published, revision, nulls")
    imported.add_argument("--dry-run", action="store_true", help="Validate the entire import and roll it back.")
    release = command("import-release", "import_release", "Load a published feature folder over the installed base.", "directory")
    release.add_argument("--cik", help="Read one ten-digit CIK from companies/ instead of the whole Parquet file.")
    release.add_argument("--dry-run", action="store_true", help="Check identities and estimate text volume without reading filings or writing values.")
    verify = command("check-release", "check_release", "Verify published passages without importing them.", "directory")
    verify.add_argument("--cik", help="Read one company's JSON by ten-digit CIK.")
    verify.add_argument("--scope", required=True, choices=["exceptions", "all"],
                        help="Check missing offsets and cross-issuer citations, or every passage. May fetch filing text.")
    ui = command("ui", "ui", "Review features, readings and evidence in this workspace until interrupted.")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--harness", default="claude-code", choices=["claude-code", "codex"],
                    help="The coding agent to install the bundled skills for (default: claude-code).")
    ui.add_argument("--base", metavar="FILE", help="A published base layer file to start from. On first run the base of every filing becomes "
                                                "the research database itself and is moved into place; a small layer is "
                                                "attached, or updated to.")
    ui.add_argument("--empty", action="store_true", help="Start a new research folder with no base layer. Without this or "
                                                         "--base, a new folder starts from the base layer's catalog and "
                                                         "reads filings from its service, which logs the questions searched.")
    ui.add_argument("--contact", metavar="TEXT", help="Your name and email, kept beside the database and sent only to "
                                                      "SEC.gov, which requires one to fetch filings.")
    ui.add_argument("--no-open", dest="open_browser", action="store_false", help="Do not open the page in a browser.")
    served = command("serve", "serve", "Answer reads of this database over HTTP until interrupted, each at the "
                     "cutoff the caller names: companies, their filings, a filing's text, and searches.")
    served.add_argument("--host", default="127.0.0.1", help="The address to listen on (default: this machine only).")
    served.add_argument("--port", type=int, default=8766)
    served.add_argument("--log", metavar="FILE", help="Append each search to this file, one JSON object a line: its "
                                                      "time, cutoff, scope and question. Without it, none is kept.")
    indexed = command("index-vectors", "index_vectors", "Build the index a search of every document reads when "
                      "the database holds too many embeddings to compare one by one, or add to it the passages "
                      "embedded since. Needs Faiss: pip install \"stated-ai[index]\".")
    indexed.add_argument("--rebuild", action="store_true", help="Train the index again instead of adding to it.")
    indexed.add_argument("--train-vectors", type=int, metavar="N",
                         help="How many embeddings to train on (default: 50 a cluster). Fewer takes less memory.")
    indexed.add_argument("--fetch", action="store_true",
                         help="Download the index published for the base layer instead of building one, then add "
                              "the passages embedded since. For a database started from the full base.")
    indexed.add_argument("--address", metavar="URL", help="With --fetch: where the layer's versions are listed "
                                                          "(default: the base layer's address).")
    listing = command("list", "list_records", "List records in creation order; continue with --after LAST_ID.")
    listing.add_argument("--full", action="store_true", help="Return complete records instead of previews.")
    listing.add_argument("--kind")
    listing.add_argument("--author", dest="author_id", help="Last editor.")
    listing.add_argument("--created-by", help="Creator, which edits never change.")
    listing.add_argument("--since", metavar="UTC_TIME", help="Created or edited at or after this UTC time or date.")
    listing.add_argument("--where", action="append", type=_where_item, metavar="KEY=VALUE",
                         help="Match a top-level attribute exactly; repeatable. VALUE is read as JSON when valid.")
    listing.add_argument("--after", metavar="RECORD_ID")
    listing.add_argument("--limit", type=int, default=100)
    links = command("links", "list_links", "List links in creation order; continue with --after LAST_LINK_ID.")
    links.add_argument("--full", action="store_true", help="Return links without previews of their ends.")
    links.add_argument("--relation")
    links.add_argument("--author", dest="author_id", help="Last editor.")
    links.add_argument("--created-by", help="Creator, which edits never change.")
    links.add_argument("--since", metavar="UTC_TIME", help="Created or edited at or after this UTC time or date.")
    links.add_argument("--after", metavar="LINK_ID")
    links.add_argument("--limit", type=int, default=100)
    ingest = command("ingest", "ingest_source",
                     "Ingest an extracted UTF-8 text file without normalization, or the text of a web page.",
                     payload="description, author_id, optional attributes")
    ingest.add_argument("source_file", nargs="?", help="Path to the extracted text file, or to a PDF")
    ingest.add_argument("--url", help="Fetch this HTML or plain-text page or PDF and ingest its text instead of a file; "
                                      "records url and retrieved_at in the Source's attributes. A cutoff sees the "
                                      "page from the day it was fetched, whatever publication date it is given.")
    tabular = command("ingest-table", "ingest_table",
                      "Ingest a CSV file as a Source: one release of structured data, public from attributes.published, "
                      "kept byte for byte so a Variable cites its row. No model sees it and it is not chunked.",
                      payload="description, author_id, attributes with published (a date) and any others")
    tabular.add_argument("table_file", help="Path to the UTF-8 CSV file, with a header row")
    source = command("source-text", "read_source_text", "Read source text as a JSON string; offsets are UTF-8 bytes.", "source_id")
    source.add_argument("--start-byte", type=int, default=0)
    source.add_argument("--end-byte", type=int)
    locate = command("locate", "locate_source_text",
                     "Find exact UTF-8 byte ranges of a quotation for citations; use - to read the quote "
                     "from stdin.", "source_id", "quote")
    locate.add_argument("--limit", type=int, default=10)
    cited = command("cited-by", "cited_by", "Records citing any part of a source byte range, in source order.", "source_id")
    cited.add_argument("--start-byte", type=int, default=0)
    cited.add_argument("--end-byte", type=int)
    cited.add_argument("--limit", type=int, default=100)
    chunk = command("chunk", "chunk_source", "Replace passages and return their count; enables document search. "
                    "With OPENAI_API_KEY or OPENROUTER_API_KEY set, each passage is also embedded.", "source_id")
    chunk.add_argument("--max-chars", type=int, default=2000)
    documents = command("search-documents", "search_documents", "Find relevant source excerpts for a research question.", "query")
    documents.add_argument("--source-id", dest="source_ids", action="append")
    documents.add_argument("--about", metavar="ID", help="Search every Source about this record, such as a company")
    documents.add_argument("--limit", dest="max_segments", type=int, default=argparse.SUPPRESS,
                           help="Maximum excerpts to return (default: 5)")
    documents.add_argument("--max-tokens", dest="max_total_tokens", type=int, default=argparse.SUPPRESS,
                           help="Total excerpt budget (default: 6000)")
    command("set-context", "set_document_context", "Set a document's title and summary, separately from evidence.",
            "source_id", payload="title, summary, author_id, optional provenance")
    command("get-context", "read_document_context", "Read document context, or null if absent.", "source_id")
    return parser


def _write_table(table, out):
    """Write a FeatureTable as CSV: nulls empty, booleans true or false, lists as JSON."""
    import csv
    cell = lambda v: "" if v is None else ("true" if v is True else "false" if v is False
                                           else json.dumps(v) if isinstance(v, list) else v)
    with open(out, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(table.columns)
        writer.writerows([cell(v) for v in row] for row in table.rows)
    return {"path": str(Path(out).resolve()), "rows": len(table.rows), "columns": list(table.columns)}


def _run_features(path, options, cutoff):
    """Run a feature's pending sessions, printing each session's result to stderr as it ends and the run's
    summary to stdout."""
    from ..features.execution import derive_features, run_features
    from ..agents.harness import ClaudeCode, Codex, install_skills
    try:
        if cutoff:
            raise ValueError(f"{options['command']} runs without a cutoff; it works at each date in turn")
        if not path.is_file():
            raise ValueError(f"Database does not exist: {path}. Use init to create it.")
        subjects = list(options["subject_ids"])
        if options["subjects_file"]:
            subjects += [line.strip() for line in Path(options["subjects_file"]).read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.startswith("#")]
        if options["method"] == "derive_features":
            made = derive_features(path, subjects, author_id=options["author_id"], start=options["start"],
                                   end=options["end"])
            print(json.dumps({"derived": [asdict(item) for item in made]}))
            return 0
        if options["harness"] != "codex" and (options["model"] or options["reasoning_effort"]):
            raise ValueError("--model and --effort apply to the codex harness")
        harness = (Codex(model=options["model"], reasoning_effort=options["reasoning_effort"])
                   if options["harness"] == "codex" else ClaudeCode())
        reading = options["reading"] or ("session" if options["harness"] == "codex" else "filing")
        if reading == "session":
            install_skills(harness)
        report = lambda result: print(json.dumps(asdict(result)), file=sys.stderr, flush=True)
        result = run_features(path, options["features"], subjects, harness=harness, workers=options["workers"],
                              start=options["start"], end=options["end"], author_id=options["author_id"],
                              max_sessions=options["max_sessions"], session_minutes=options["session_minutes"],
                              skip_unchanged=options["skip_unchanged"], forms=options["forms"],
                              items=options["items"], on_result=report, reading=reading,
                              questions=options["questions"], max_age_months=options["max_age_months"],
                              passage_limit=options["passage_limit"])
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        message = f"Not found: {error.args[0]}" if isinstance(error, KeyError) and error.args else str(error)
        print(json.dumps({"error": message}), file=sys.stderr)
        return 1
    print(json.dumps({"features": list(result.keys), "remaining": result.remaining,
                      "elapsed_seconds": result.elapsed_seconds, "usage": result.usage,
                      "sessions": sum(s.session for s in result.sessions),
                      "confirmed_without_session": sum(not s.session for s in result.sessions),
                      "done": sum(s.done for s in result.sessions),
                      "failed": [asdict(s) for s in result.sessions if not s.done],
                      "derived": len([d for d in result.derived if d.id]),
                      "not_derived": [asdict(d) for d in result.derived if d.problem]}))
    return int(reading != "session" and any(not s.done for s in result.sessions))


def _add_document_context(db, source, author_id):
    """Give a newly ingested Source a model-written title and summary when OpenRouter is configured.

    The Source is already committed, so a failed call only warns; context is a retrieval aid, not evidence.
    """
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        return
    try:
        writer = OpenRouterContextWriter(os.environ.get("STATED_CONTEXT_MODEL", "openai/gpt-6-luna"),
                                         reasoning_effort=os.environ.get("STATED_CONTEXT_REASONING", "low"))
        write_document_context(db, source.id, writer=writer, author_id=author_id)
    except (ValueError, RuntimeError) as error:
        print(json.dumps({"warning": f"Source {source.id} was ingested without document context: {error}"}),
              file=sys.stderr)


def _embed_passages(db, source_id):
    """Embed a newly chunked Source's passages when OpenAI or OpenRouter is configured.

    The passages are already committed, so a failed call only warns; the Source stays searchable by its words.
    """
    try:
        if embedder := embedder_from_environment():
            embed_source(db, source_id, embedder=embedder)
    except (ValueError, RuntimeError) as error:
        print(json.dumps({"warning": f"Source {source_id} was chunked without passage embeddings: {error}"}),
              file=sys.stderr)


def _search_documents(db, options):
    if reranker_off():
        raise ValueError("document search is off here (STATED_RERANKER=0), so no passage is scored: read a document "
                         "with `source-text SOURCE_ID` and find a passage in it with `locate SOURCE_ID \"WORDS\"`")
    try:
        import tiktoken
    except ImportError:
        raise RuntimeError("Document search requires tiktoken; install with: python -m pip install 'tiktoken>=0.12,<1'") from None
    encoding = tiktoken.get_encoding(os.environ.get("STATED_TOKEN_ENCODING", "cl100k_base"))
    reranker = OpenRouterReranker(os.environ.get("STATED_RERANKER_MODEL", "voyageai/rerank-2.5"))
    result = retrieve(db, reranker=reranker, embedder=embedder_from_environment(),  # OpenAI's key if set, else the reranker's.
                      count_tokens=lambda text: len(encoding.encode(text, disallowed_special=())), **options)
    return [{**asdict(excerpt.segment), "token_count": excerpt.token_count} for excerpt in result.excerpts]


PREVIEW_ATTRIBUTES = ("basis", "status", "key", "value", "published")


def _preview(record, *, edits=True):
    """ID, kind, the start of the text, a few telling attributes, the number of citations and, with
    edits, who last edited the record (and created it, when that differs), when, and its layer."""
    preview = {"id": record.id, "kind": record.kind,
               "text": record.text if len(record.text) <= 200 else record.text[:199] + "…"}
    preview |= {name: record.attributes[name] for name in PREVIEW_ATTRIBUTES if name in record.attributes}
    if isinstance(citations := record.attributes.get("citations"), list) and citations:
        preview["citations"] = len(citations)
    if edits:
        preview["author_id"] = record.author_id
        if record.created_by != record.author_id:
            preview["created_by"] = record.created_by
        preview["updated_at"] = record.updated_at
        preview["as_of"] = record.as_of
        preview["layer"] = record.layer
    return preview


def _compact(db, method, result, options):
    """Previews in place of full records for search, list and expand; linked records previewed on each link."""
    if method == "search_records":
        return [_preview(record) for record in result]
    if method in ("list_records", "sources_about"):
        return {"records": [_preview(record) for record in result.records], "has_more": result.has_more}
    if method == "connections":  # The other end of each link sits beside it, so no second lookup is needed.
        other = lambda link: link.from_id if link.to_id == options["record_id"] else link.to_id
        return {"links": [asdict(link) | {"other": _preview(result.records[other(link)], edits=False)}
                          for link in result.links], "has_more": result.has_more}
    if method == "list_links":
        return {"links": [asdict(link) | {"from": _preview(db.read(link.from_id), edits=False),
                                          "to": _preview(db.read(link.to_id), edits=False)}
                          for link in result.links], "has_more": result.has_more}
    return {"reached": [_preview(r.record) | {"depth": r.depth, "path": [
                {"id": link.id, "from_id": link.from_id, "to_id": link.to_id, "relation": link.relation}
                for link in r.path]} for r in result.reached],
            "capped": list(result.capped), "has_more": result.has_more}


# Every result is a JSON object; collections sit under a named key so parsers can rely on one shape.
# The store methods a read-only session may call: each reads the graph or its documents and writes nothing.
READS = frozenset({"layers", "read", "read_link", "search_records", "search_documents", "list_records", "list_links",
                   "connections", "sources_about", "expand", "relation_usage", "relationships", "cited_by", "read_source_text",
                   "locate_source_text", "read_document_context", "check_model", "state_rows", "read_feature",
                   "list_features", "feature_values", "pending_work", "check_answer"})

LIST_KEYS = {"search_records": "records", "search_documents": "excerpts", "locate_source_text": "matches",
             "state_rows": "rows", "list_features": "features",
             "relation_usage": "relations", "relationships": "relationships", "layers": "layers"}


def _shape(method, result):
    if method in LIST_KEYS and isinstance(result, (list, tuple)):
        return {LIST_KEYS[method]: list(result)}
    if method == "connections" and not isinstance(result, dict):  # --full: connected records as a list.
        return {"links": result.links, "has_more": result.has_more, "records": list(result.records.values())}
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    options = vars(_parser(full="--help-all" in argv).parse_args(argv))
    given, as_of, read_only = options.pop("db"), options.pop("as_of"), options.pop("read_only")
    fixed = os.environ.get("STATED_AS_OF") or None
    if read_only and options["method"] not in READS:  # Whoever started the session set this; no command lifts it.
        print(json.dumps({"error": f"{options['command']} is not available in a read-only session, which searches "
                                   "and reads the graph and its documents and writes nothing"}), file=sys.stderr)
        return 1
    if options["method"] == "doctor":
        from .doctor import diagnose, format_report
        report = diagnose(Path(given) if given else None)
        print(json.dumps(report) if options["json"] else format_report(report))
        return 0 if report["ok"] else 1
    if options["method"] == "examples":
        from ..examples import run
        try:
            if as_of:
                raise ValueError("Run the fixed examples without a cutoff.")
            run(options["example"], options["returns"])
            return 0
        except (ImportError, OSError, ValueError) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 1
    if options["method"] == "demo":
        from ..examples.demo import prepare
        from ..ui.server import run_app
        try:
            if as_of:
                raise ValueError("prepare the example without a cutoff, then read it with --as-of")
            path = prepare(options["folder"])
            if options["prepare_only"]:
                print(json.dumps({"database": str(path)}))
                return 0
            print("Open customer_concentration, Skyworks, then Apple under Members standing to see the filing excerpt.")
            return run_app(path, port=options["port"], open_browser=options["open_browser"])
        except (OSError, ValueError, sqlite3.Error) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 1
    if options["method"] == "ui":
        from ..ui.server import serve
        try:
            return serve(given, harness_name=options["harness"], port=options["port"], base=options["base"],
                         contact=options["contact"], open_browser=options["open_browser"], empty=options["empty"])
        except (OSError, ValueError, sqlite3.Error) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 1
    if options["method"] == "serve":
        from ..catalog.serve import serve
        try:
            return serve(given or "research.sqlite", host=options["host"], port=options["port"], log=options["log"])
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 1
    path = Path(given or "research.sqlite")
    if options["method"] == "index_vectors":
        from ..catalog.pull import BASE
        from ..retrieval.vector_index import fetch_index, index_vectors
        try:
            def say(line):  # To the error stream: the result alone goes to standard output.
                print(line, file=sys.stderr, flush=True)
            if options["fetch"]:
                if options["rebuild"] or options["train_vectors"]:
                    raise ValueError("--fetch downloads an index as built; it takes no --rebuild or --train-vectors")
                print(json.dumps(fetch_index(path, options["address"] or BASE, say=say)))
            elif options["address"]:
                raise ValueError("--address goes with --fetch")
            else:
                print(json.dumps(index_vectors(path, rebuild=options["rebuild"], train_vectors=options["train_vectors"], say=say)))
            return 0
        except (OSError, ValueError, sqlite3.Error) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 1
    if options["method"] in ("run_features", "derive_features"):
        return _run_features(path, options, fixed or as_of)
    if options.get("where") is not None:
        options["where"] = dict(options["where"])
    method = options.pop("method")
    options.pop("command")
    try:
        if str(path) == ":memory:":
            raise ValueError("The CLI requires a persistent database file")
        if fixed and as_of != fixed:  # A session's cutoff is set by whoever started it, not chosen per command.
            raise ValueError(f"the cutoff is fixed at {fixed} by STATED_AS_OF")
        if method is not None and not path.is_file():
            raise ValueError(f"Database does not exist: {path}. Use init to create it.")
        payload = {}
        if filename := options.pop("input", None):
            raw = sys.stdin.read() if filename == "-" else Path(filename).read_text(encoding="utf-8")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("--input must contain a JSON object")
        if method == "ingest_source":
            filename, url = options.pop("source_file"), options.pop("url")
            if (filename is None) == (url is None):
                raise ValueError("give ingest a text file or --url, not both")
            if url is not None and as_of:
                raise ValueError("ingest --url is off at a cutoff: a fetched page carries today's date; "
                                 "ingest a file with its publication date in attributes.published")
            if url is None:
                data = Path(filename).read_bytes()  # A PDF is read for its text; anything else is the text itself.
                options["document_text"] = pdf_text(data) if data.startswith(b"%PDF-") else data.decode("utf-8")
            else:
                page = fetch_page(url, contact=contact(path))
                options["document_text"] = page.text
                if not isinstance(payload.get("attributes") or {}, dict):
                    raise ValueError("attributes must be a JSON object")
                # The time of the fetch is the command's to say: a cutoff sees the page from that day at the earliest.
                payload["attributes"] = ({"url": page.url} | (payload.get("attributes") or {})
                                         | {"retrieved_at": page.retrieved_at})
        if method == "ingest_table":
            options["table_text"] = Path(options.pop("table_file")).read_bytes().decode("utf-8")
        if (subjects_file := options.pop("subjects_file", None)) is not None:
            lines = Path(subjects_file).read_text(encoding="utf-8").splitlines()
            options["subject_ids"] = (options["subject_ids"] or []) + [
                line.strip() for line in lines if line.strip() and not line.startswith("#")]
        if "date" in options:
            if (date := options.pop("date")) is not None:
                if options.get("start") or options.get("end"):
                    raise ValueError("give --date or --from/--to, not both")
                options["start"] = options["end"] = date
        if options.get("quote") == "-":  # Drop the final newline a heredoc adds.
            options["quote"] = sys.stdin.read().removesuffix("\n")
        if options.keys() & payload.keys():
            raise ValueError("JSON input must not repeat arguments supplied by the command")
        out = options.pop("out", None)
        own = options.pop("layer", "workspace")
        started = None
        if options.pop("catalog", False):
            from ..catalog.pull import start_from_catalog
            started = start_from_catalog(path, layer=own)
        with RecordStore(path, layer=own, as_of=as_of, read_only=read_only or method == "check_release") as db:
            # Positional IDs may be unique prefixes of 8+ characters, like the short IDs in reports.
            for name in ("record_id", "source_id", "from_id", "to_id", "link_id", "model_id", "keep_id", "duplicate_id",
                         "entity_id", "about"):
                if options.get(name) is not None:
                    options[name] = db.resolve_id(options[name], link=name == "link_id")
            if "seed_ids" in options:
                options["seed_ids"] = [db.resolve_id(seed) for seed in options["seed_ids"]]
            if method == "search_documents":
                result = _search_documents(db, options)
            elif method == "check_answer":
                result = check_answer(db, payload)
            else:
                full = options.pop("full", True)
                result = (getattr(db, method)(**options, **payload) if method
                          else {"database": str(path.resolve())})
                if method is None and (db.start_own_layer(own) or started):  # init on a published layer file, or from a catalog.
                    result["built_on"] = [{"layer": layer.name, "version": layer.version} for layer in db.layers()[1:]]
                if not full:
                    result = _compact(db, method, result, options)
                if method == "ingest_source":
                    _add_document_context(db, result, payload["author_id"])
                if method == "chunk_source":
                    _embed_passages(db, options["source_id"])
                if method in ("feature_table", "member_table"):
                    result = _write_table(result, out)
        print(json.dumps(_shape(method, result), default=asdict, allow_nan=False))
        if method == "check_release" and not result["evidence_ok"]:
            return 1
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as error:
        message = f"Not found: {error.args[0]}" if isinstance(error, KeyError) and error.args else str(error)
        print(json.dumps({"error": message}), file=sys.stderr)
        return 1
