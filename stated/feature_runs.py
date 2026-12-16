"""Run pending features at each subject's cutoffs. The default reader takes one feature at a time
from the latest filing. Group readings share one filing across related numeric fields.
Pair readings compare two filings. Full agent sessions share all features
due for the subject on that date. A feature with no new document about the subject
since it was last read is confirmed without a session: a document is about a subject when its Source is
linked `about` the subject's Entity. A reading that says when it expires, the first date it would no longer
hold with no new document, gets a session on that date instead, and each check made without one carries the
expiry forward. A session is told which documents those are: the ones about the subject published since
the features due were last read, so that it reads them and does not rely on a search to find them.

Subjects run in parallel, up to the number of workers; each subject's dates run in order, since each session
starts from the value the one before left. A session that ends without its date done stops that subject's
run, because the dates after it would start from the wrong value. The pending list is the run's only state:
a run that stops, for whatever reason, is picked up by running it again. Sessions run in an empty folder,
with the web off and Stated's own fetching off, so what they can read is what the cutoff shows them.
After a subject's sessions, its derived features are computed mechanically, date by date.
"""

from calendar import monthrange
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import date, timedelta
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import threading
import time

from .store import RecordStore, _names
from .harness import ClaudeCode, HarnessError, UsageLimit
from .reranking import reranker_off

RETRY_MINUTES = 15  # How long to wait at a usage limit when the harness does not say when it resets.
NEW_DOCUMENTS = 20  # How many of the documents a session has to read its prompt lists.
_sleep = time.sleep


@dataclass(frozen=True)
class CallUsage:
    """One harness invocation. Missing counters stay unknown, including on timeouts."""

    seconds: float
    outcome: str
    models: tuple[str, ...] = ()
    input_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    cache_read_input_tokens: int | None = None
    output_tokens: int | None = None
    total_cost_usd: float | None = None
    num_turns: int | None = None


@dataclass(frozen=True)
class SessionResult:
    subject_id: str
    subject: str
    date: str
    keys: tuple[str, ...]  # The features due on the date that this result covers.
    done: bool  # Each of them has a value or a check for the subject on the date.
    detail: str  # The agent's last message, why the session failed, or why no session was needed.
    session: bool  # Whether an agent session ran; False when nothing new had been published.
    calls: tuple[CallUsage, ...] = ()


@dataclass(frozen=True)
class DerivedAt:
    subject_id: str
    date: str
    key: str
    value: object
    id: str | None  # The value written, if any.
    problem: str | None  # Why none was, if it could not be.


@dataclass(frozen=True)
class FeatureRun:
    keys: tuple[str, ...]
    sessions: tuple[SessionResult, ...]
    remaining: int  # Scheduled dates still pending over the subjects and range when the run ended.
    derived: tuple[DerivedAt, ...] = ()
    elapsed_seconds: float = 0

    @property
    def usage(self) -> dict:
        """Only report a total if every invocation reported that counter."""
        calls = [call for result in self.sessions for call in result.calls]
        totals = {}
        for field in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                      "output_tokens", "num_turns", "total_cost_usd"):
            values = [getattr(call, field) for call in calls]
            totals[field] = None if None in values else sum(values)
        return {"calls": len(calls), "models": sorted({model for call in calls for model in call.models}),
                "usage_limits": sum(call.outcome == "limited" for call in calls),
                "failed_calls": sum(call.outcome == "failed" for call in calls),
                "call_seconds": sum(call.seconds for call in calls), **totals}


def _invoke(harness, calls, prompt, *, single=False, **options):
    """Keep the meter local to this attempt even when subjects share a harness."""
    usage = {}
    outcome = "failed"
    if isinstance(harness, ClaudeCode):
        options["usage"] = usage
    start = time.monotonic()
    try:
        invoke = getattr(harness, "answer_filing", harness.answer) if single else harness.run
        reply = invoke(prompt, **options)
        outcome = "ok"
        return reply
    except UsageLimit:
        outcome = "limited"
        raise
    finally:
        calls.append(CallUsage(time.monotonic() - start, outcome, **usage))


def derive_features(db_path: str | Path, subject_ids, *, author_id: str, start: str | None = None,
                    end: str | None = None) -> tuple[DerivedAt, ...]:
    """Compute each subject's derived features at every date from `start` to `end` on which a value of a
    feature they read is dated, in date order, each from the inputs recorded as of that date. Running it
    again after more inputs are written brings the derived values in line: a date's newer value is the
    latest version for that date."""
    from .features import derive
    from .formulas import parse
    db_path = Path(db_path).resolve()
    with RecordStore(db_path) as db:
        subjects = [db.read(db.resolve_id(s)).id for s in dict.fromkeys(subject_ids)]
        current = {d.key: d for d in db.list_features()}
        read = {name for d in current.values() if d.formula for name in parse(d.formula)[1] if name in current}
        dates = {subject: [] for subject in subjects}
        if not read:
            return ()
        for subject in subjects:  # Each subject's dates on which an input changed, in order.
            dates[subject] = sorted({row[0] for row in db._db.execute(
                f"""SELECT v.as_of FROM records v JOIN links a ON a.from_key = v.record_key
                    WHERE v.kind = 'Variable' AND a.relation = 'about' AND a.to_key = ?
                      AND json_extract(v.attributes, '$.feature') IN ({','.join('?' * len(read))})
                      AND v.as_of BETWEEN ? AND ?""",
                (db._record_key(subject), *(current[k].id for k in sorted(read)), start or "0000-00-00",
                 end or "9999-99-99"))})
    results = []
    for subject in subjects:
        for day in dates[subject]:
            with RecordStore(db_path, as_of=day) as store:
                results += [DerivedAt(subject, day, d.key, d.value, d.id, d.problem)
                            for d in derive(store, subject, author_id=author_id)]
    return tuple(results)


def run_features(db_path: str | Path, features, subject_ids, *, harness, workers: int = 1,
                 start: str | None = None, end: str | None = None, author_id: str | None = None,
                 max_sessions: int | None = None, session_minutes: float = 20, skip_unchanged: bool = True,
                 forms=(), items=(), on_result=lambda result: None, reading: str = "filing",
                 questions=(), redactions=None, max_age_months: int | None = None,
                 passage_limit: int | None = None, filing_search=None, subject_dates=None, group_support=None,
                 document_type=None,
                 passage_ranges: dict[str, list[tuple[int, int]]] | None = None) -> FeatureRun:
    """Run the pending dates of `features` over `subject_ids` from `start` to `end`, as pending_work reads
    them, with up to `workers` subjects at a time and at most `max_sessions` agent sessions. At each of a
    subject's dates, in order, a feature that has a value and no new document about the subject since it
    was last read is confirmed unless expired or `skip_unchanged` is False. With `forms` or `items`,
    only a document whose `form` is one of the forms, or whose `items` (an
    8-K's) include one of the items, counts as new: a run of a feature that only such documents can change
    opens no session for the others, and a later session is not told of them as new. They are read from
    the documents' attributes, never from their text.
    For an imported document_type only matching sources count. Retrieval uses local keyword
    ranking and segment extraction unless a custom filing_search is supplied.
    A usage limit is waited out and the session tried again.
    The default `reading="filing"` retrieves excerpts from the newest counted document and requests
    one tool-free answer per feature. Claude Code uses Haiku 5.5. Stated checks citations and writes
    the readings. Supply `filing_search` for custom retrieval providers. Use `reading="session"` for a
    full agent session that searches and writes for itself.
    Optional `subject_dates` restricts each Entity ID to a subset of scheduled cutoffs.
    With `reading` "group", related numeric fields share one prompt, period and filing.
    Optional group_support receives {key: (value, cited_numbers)} and passage texts and returns
    additional one-based passage numbers by key. All citations are verified against the source.
    With `reading` "pair", a scalar reading compares the two newest counted documents in one request.
    With `passage_limit`, all questions share that many passages at most for each reading.
    For a single reading, `passage_ranges` supplies exact UTF-8 byte ranges per Source ID instead of
    a search. Stated still selects the Source at the cutoff and resolves every citation there.
    With `max_age_months`, the document must have been published strictly after the cutoff less that many
    calendar months. Stated computes the expiry and writes an unknown without a request once it lapses."""
    began = time.monotonic()
    forms, items = _names(forms, "forms"), _names(items, "items")
    if document_type is not None:
        if forms or items or reading == "session" or not isinstance(document_type, str) or not document_type.strip():
            raise ValueError("Use a nonblank document_type without forms, items or full sessions")
    if max_age_months is not None:
        if type(max_age_months) is not int or max_age_months < 1:
            raise ValueError("max_age_months must be a positive integer")
        if reading != "filing":
            raise ValueError("max_age_months requires a single reading of the newest matching document")
    if redactions is not None and reading != "filing":
        raise ValueError("redactions require a single reading with tools off")
    if group_support is not None and (reading != "group" or not callable(group_support)):
        raise ValueError("group_support requires a callable and a group reading")
    if reading not in ("filing", "pair", "group", "session"):
        raise ValueError("reading is filing, pair, group or session")
    questions = _names(questions, "questions")
    if filing_search is not None and (reading == "session" or passage_ranges is not None):
        raise ValueError("filing_search requires a filing, group or pair without supplied passage ranges")
    if passage_ranges is not None:
        if reading not in ("filing", "group") or questions:
            raise ValueError("passage_ranges requires a single reading without search questions")
        if not isinstance(passage_ranges, dict):
            raise ValueError("passage_ranges must map Source IDs to byte ranges")
    if reading == "session":
        if passage_limit is not None:
            raise ValueError("passage_limit requires a single reading or pair")
        if questions:
            raise ValueError("questions choose a single reading or pair's excerpts; a session searches for itself")
    else:
        from .single_reading import passage_limits
        if not hasattr(harness, "answer"):
            raise ValueError(f"a single reading needs a harness that answers one request without tools; {harness.name} does not")
        if reading == "pair":
            passage_limits(2 * (len(questions) or 1), passage_limit)
        else:
            passage_limits(len(questions) or 1, passage_limit)
    if (forms or items) and not skip_unchanged:
        raise ValueError("forms and items choose the documents that count as new, so they need skip_unchanged")
    if not isinstance(workers, int) or isinstance(workers, bool) or not 1 <= workers <= 32:
        raise ValueError("workers must be an integer from 1 to 32")
    if max_sessions is not None and (not isinstance(max_sessions, int) or max_sessions < 1):
        raise ValueError("max_sessions must be a positive integer")
    if isinstance(features, str):
        features = [features]
    db_path = Path(db_path).resolve()
    subject_ids = list(subject_ids)
    if redactions is not None:
        if any(subject not in redactions for subject in subject_ids):
            raise ValueError("supply redactions for every subject")
        redactions = {key: tuple(redactions[key]) if isinstance(redactions[key], (tuple, list)) else None
                      for key in subject_ids}
        if any(names is None for names in redactions.values()):
            raise ValueError("supply a list of issuer aliases")
    from .features import _missing_dates, _schedule, _subjects
    with RecordStore(db_path) as db:
        definitions = list({d.id: d for d in (db.read_feature(f) for f in features)}.values())
        if not definitions:
            raise ValueError("name one or more features")
        from .tables import schema
        if any(map(schema, definitions)) and (reading != "filing" or redactions is not None):
            raise ValueError("Table features require a single unredacted filing")
        if reading == "group":
            if any(d.type not in ("number", "count") or _is_set(d) for d in definitions):
                raise ValueError("a group reading needs scalar numeric features")
            if len({d.key for d in definitions}) != len(definitions):
                raise ValueError("a group reading needs distinct feature keys")
        if reading == "pair" and any(_is_set(d) for d in definitions):
            raise ValueError("a pair reading requires a single value per feature, not a set")
        names = _subjects(db, subject_ids)
        schedules = [_schedule(db, d, start, end) for d in definitions]
    if subject_dates is not None:
        allowed = {day for _, _, dates in schedules for day in dates}
        if set(subject_dates) != set(names) or any(not allowed.issuperset(days) for days in subject_dates.values()):
            raise ValueError("subject_dates must supply scheduled dates for each selected Entity")

    def missing(db, definition, subject_id, finish, dates):
        if subject_dates is not None:
            dates = [d for d in dates if d in subject_dates[subject_id]]
        return _missing_dates(db, definition, subject_id, finish, dates)

    if reading != "session" and filing_search is None and passage_ranges is None:
        from .filing_search import FilingSearch, LocalSearch
        filing_search = LocalSearch() if document_type else FilingSearch.configured()
    first = min(begin for begin, _, _ in schedules)
    last = max(finish for _, finish, _ in schedules)
    author = author_id or f"feature-run/{harness.name}"
    lock, results, derived, started = threading.Lock(), [], [], [0]

    def claim() -> bool:
        with lock:
            if max_sessions is not None and started[0] >= max_sessions:
                return False
            started[0] += 1
            return True

    def report(result) -> None:
        with lock:
            results.append(result)
        on_result(result)

    def subject_run(subject_id: str, due: dict) -> None:
        for day, definitions_due in sorted(due.items()):
            if skip_unchanged:
                definitions_due = _confirm_unchanged(db_path, subject_id, names[subject_id], day, definitions_due,
                                                     f"{author}/no-new-documents", report, forms, items,
                                                     max_age_months, document_type)
            if not definitions_due:
                continue
            if not claim():
                break
            if reading != "session":
                result = _single(db_path, definitions_due, subject_id, names[subject_id], day, harness, author,
                                 session_minutes, forms, items, questions, redactions, max_age_months, passage_limit,
                                 pair=reading == "pair", grouped=reading == "group", group_support=group_support,
                                 passage_ranges=passage_ranges, filing_search=filing_search,
                                 document_type=document_type)
            else:
                result = _session(db_path, definitions_due, subject_id, names[subject_id], day, harness, author,
                                  session_minutes, forms, items)
            report(result)
            if not result.done:
                break
        made = derive_features(db_path, [subject_id], author_id=author, start=first, end=last)
        with lock:
            derived.extend(made)
        for item in made:
            on_result(item)

    # Plan at most one subject per worker. The public pending list is paged and may end
    # halfway through a subject, so use the same underlying dates without its result limit.
    with RecordStore(db_path) as db, ThreadPoolExecutor(workers) as pool:
        running = set()
        for subject_id in names:
            if len(running) == workers:
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
            due = {}
            for definition, (_, finish, dates) in zip(definitions, schedules):
                for day in missing(db, definition, subject_id, finish, dates):
                    due.setdefault(day, []).append(definition)
            if due:
                running.add(pool.submit(subject_run, subject_id, due))
        for future in running:
            future.result()
        remaining = sum(len(missing(db, definition, subject_id, finish, dates))
                        for definition, (_, finish, dates) in zip(definitions, schedules) for subject_id in names)
    return FeatureRun(tuple(d.key for d in definitions), tuple(results), remaining, tuple(derived),
                      time.monotonic() - began)


def _expiry(published: str, months: int) -> str:
    """First cutoff whose trailing window excludes the publication day. If that day is missing
    in the target month, every day of that month still includes it, so expire on the next first."""
    day = date.fromisoformat(published[:10])
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    if year > 9999:
        raise ValueError("max_age_months places expiry beyond the calendar")
    offset = min(day.day - 1, monthrange(year, month)[1])
    return (date(year, month, 1) + timedelta(days=offset)).isoformat()


def _confirm_unchanged(db_path: Path, subject_id: str, subject: str, day: str, definitions, author: str, report,
                       forms: tuple[str, ...] = (), items: tuple[str, ...] = (), max_age_months=None,
                       document_type=None):
    """Confirm, without a session, each definition whose latest value about the subject was last read on or
    after the latest publication date of a document about it and whose latest reading has not expired by the
    date; return the definitions that need a session. With `forms` or `items`, only the documents they name
    are counted."""
    from .features import _latest
    left = []
    with RecordStore(db_path, as_of=day) as db:
        where, args = db._source_scope(subject_id, forms, items, document_type)
        published = db._db.execute(
            f"""SELECT max(substr(json_extract(r.attributes, '$.published'), 1, 10)) FROM records r
                JOIN links a ON a.from_key = r.record_key WHERE {where}""", args).fetchone()[0]
        window_end = _expiry(published, max_age_months) if published and max_age_months else None
        counted = "document about the subject" + (" of the forms and items this run counts" if forms or items else "")
        for definition in definitions:
            latest = _latest(db, definition.id, subject_id)
            if latest is None:
                left.append(definition)
                continue
            check = db._db.execute(
                "SELECT as_of, expires FROM feature_checks WHERE value_key = ? AND as_of < ? ORDER BY as_of DESC "
                "LIMIT 1", (db._record_key(latest.id), day)).fetchone()
            read_on, expires = check or (latest.as_of, latest.attributes.get("expires"))
            if window_end:
                # Also covers an earlier run whose model omitted or miscalculated the expiry.
                expired_unknown = read_on >= window_end and latest.attributes.get("value") is None
                expires = None if expired_unknown else window_end
            if (published is not None and published > read_on) or (expires is not None and expires <= day):
                left.append(definition)
                continue
            db.confirm_value(latest.id, author_id=author, expires=expires)
            report(SessionResult(subject_id, subject, day, (definition.key,), True,
                                 f"No new {counted} since {read_on}; confirmed {latest.id}.", False))
    return left


def _single(db_path: Path, definitions, subject_id: str, subject: str, day: str, harness, author: str,
            minutes: float, forms, items, questions=(), redactions=None, max_age_months=None,
            passage_limit=None, *, pair=False, grouped=False, passage_ranges=None, filing_search=None, document_type=None,
            preview=None, group_support=None) -> SessionResult:
    """Read the latest filing per feature or once for a group of related numbers."""
    from . import single_reading
    # Preview uses the same request, citation checks and retry on a read-only connection.
    save = single_reading.write if preview is None else preview
    notes = []
    calls = []
    batches = [definitions] if grouped else [[d] for d in definitions]
    for batch in batches:
        definition = batch[0]
        try:
            with RecordStore(db_path, as_of=day, read_only=preview is not None) as db:
                count = 2 if pair else 1
                documents = db.sources_about(subject_id, forms=forms, items=items, limit=count,
                                             document_type=document_type).records
                document = documents[0] if documents else None
                expires = (_expiry(document.attributes["published"], max_age_months)
                           if document and max_age_months else None)
                if len(documents) < count or (expires and day >= expires):
                    answer = single_reading.nothing(definition)
                    if pair:
                        answer["text"] = "Fewer than two matching documents were visible at the cutoff."
                    elif document:
                        answer["text"] = (f"The latest counted document {document.id}, published "
                                          f"{document.attributes['published'][:10]}, fell outside the "
                                          f"{max_age_months}-month window on {expires}.")
                    notes.extend(save(db, d, subject_id, (), answer, author) for d in batch)
                    continue
                queries = questions or " ".join(single_reading.question(d) for d in batch)
                limits = single_reading.passage_limits(2, passage_limit) if pair else [passage_limit]
                excerpts = []
                for doc, share in zip(documents, limits, strict=True):
                    if passage_ranges is not None:
                        passages = single_reading.selected(db, doc.id, passage_ranges.get(doc.id), share)
                    else:
                        passages = single_reading.excerpt(db, doc, queries, search=filing_search, limit=share)
                    if not passages:
                        # An empty search must never retire standing members or compare just one document.
                        if pair or _is_set(definition):
                            raise ValueError(f"no passage of {doc.id} could be read")
                        answer = single_reading.nothing(definition)
                        answer["text"] = f"No relevant passage selected from {doc.id}."
                        notes.extend(save(db, d, subject_id, (), answer, author) for d in batch)
                        break
                    excerpts.append((doc, passages))
                if not excerpts:
                    continue
                standing = {m["member"]: m["value"] for m in single_reading.members(db, definition.id, subject_id)} \
                    if single_reading._is_set(definition) else None
            blind = None
            if grouped:
                prompt = single_reading.group_prompt(batch, subject, day, excerpts[0])
            elif redactions is not None:
                from .redactions import BlindReading
                blind = BlindReading(subject, redactions[subject_id], excerpts[0][1])
                prompt = blind.prompt(definition, day, document)
            else:
                prompt = single_reading.prompt(definition, subject, day, excerpts, standing)
            if expires:
                prompt += ("\nThe document qualifies under the configured publication window. "
                           "Stated calculates the expiry. Leave expires out of the answer.")
            for second in (False, True):
                while True:
                    try:
                        with tempfile.TemporaryDirectory() as folder:
                            reply = _invoke(harness, calls, prompt, single=True, cwd=folder, timeout=minutes * 60)
                        break
                    except UsageLimit as limit:
                        if preview is not None:
                            raise
                        _sleep(limit.resets_at - time.time() + 30 if limit.resets_at and limit.resets_at > time.time()
                               else RETRY_MINUTES * 60)
                try:
                    if grouped:
                        with RecordStore(db_path, as_of=day) as db:
                            notes.append(single_reading.write_group(
                                db, batch, subject_id, excerpts, reply, author, group_support))
                        break
                    answer = single_reading.parse(definition, reply)
                    if blind:
                        answer = blind.restore(answer)
                    if expires:
                        answer["expires"] = expires
                    with RecordStore(db_path, as_of=day, read_only=preview is not None) as db:
                        notes.append(save(db, definition, subject_id, excerpts, answer, author))
                    break
                except ValueError as error:
                    if second:
                        raise
                    # An answer that cannot be written is sent back once, with the reason.
                    if blind:
                        # Never echo a restored quote or a graph identifier into the retry.
                        prompt = single_reading.again(prompt, "", "invalid answer or citation")
                    else:
                        prompt = single_reading.again(prompt, reply, error)
        except (HarnessError, ValueError, KeyError, RuntimeError, OSError) as error:
            if preview is not None:
                raise
            notes.append(f"{', '.join(d.key for d in batch)}: nothing written: {error}")
    undone = []
    if preview is None:
        with RecordStore(db_path, as_of=day) as db:
            undone = [d.key for d in definitions if db.pending_work(d.id, [subject_id], start=day, end=day).total]
    return SessionResult(subject_id, subject, day, tuple(d.key for d in definitions), not undone,
                         " ".join(notes)[:2000], True, tuple(calls))


def _named(db_path: Path, subject_id: str, subject: str, day: str) -> str:
    """The subject's name, with the name its latest visible document gives it (a Source's `company`) when
    that differs. An Entity keeps one name while a filer changes its own, and a session shown only the old
    name takes the filer's documents for another company's."""
    with RecordStore(db_path, as_of=day) as db:
        row = db._db.execute(
            f"""SELECT json_extract(s.attributes, '$.company') FROM records s JOIN links a ON a.from_key = s.record_key
                WHERE s.kind = 'Source' AND a.relation = 'about' AND a.to_key = ? AND {db._seen('s')}
                  AND json_type(s.attributes, '$.company') = 'text'
                ORDER BY json_extract(s.attributes, '$.published') DESC, s.record_key DESC LIMIT 1""",
            (db._record_key(subject_id),)).fetchone()
    if row is None or row[0].strip().casefold() == subject.strip().casefold():
        return subject
    return f"{subject}, named {row[0].strip()} on its latest document: one subject under both names"


def _new_documents(db_path: Path, definitions, subject_id: str, day: str, forms, items) -> str:
    """What the session is told about the documents it has to read: those about the subject published since
    the features due were last read, newest first, or the latest ones when a feature has no value yet."""
    from .features import _latest
    with RecordStore(db_path, as_of=day) as db:
        read_on = []
        for definition in definitions:
            latest = _latest(db, definition.id, subject_id)
            check = latest and db._db.execute(
                "SELECT as_of FROM feature_checks WHERE value_key = ? AND as_of < ? ORDER BY as_of DESC LIMIT 1",
                (db._record_key(latest.id), day)).fetchone()
            read_on.append(latest and (check[0] if check else latest.as_of))
        since = None if None in read_on else min(read_on)
        page = db.sources_about(subject_id, since=since, limit=NEW_DOCUMENTS, forms=forms, items=items)
    flags = [f"--form={form}" for form in forms] + [f"--item={item}" for item in items]
    scope = f"This run counts documents matching any of {shlex.join(flags)}. " if flags else ""
    if since is None:
        heading = "At least one feature has no value yet. The latest documents about the subject, newest first:"
    else:
        heading = (f"Documents about the subject published since these features were last read ({since}), "
                   "newest first:")
    if not page.records:
        noun = "matching document" if flags else "document"
        return scope + (f"No {noun} about the subject is visible." if since is None else
                        f"No {noun} about the subject has been published since these features were last read ({since}).")
    listed = "\n".join(f"- {r.attributes.get('published', 'undated')}: {' '.join(r.text.split())[:160]} "
                       f"(Source {r.id})" for r in page.records)
    more = ""
    if page.has_more:
        if since:
            flags.extend(["--since", since])
        command = shlex.join(["stated", "sources", subject_id, *flags, "--offset", str(len(page.records))])
        more = (f"\nGet the next page with `{command}`. While has_more is true, increase --offset "
                "by the number of records returned.")
    return f"{scope}{heading}\n{listed}{more}\nRead each of them before you write or confirm a value."


def _session(db_path: Path, definitions, subject_id: str, subject: str, day: str, harness, author: str,
             minutes: float, forms, items) -> SessionResult:
    """One fresh session at the date's cutoff for every feature due then, tried again after a usage limit;
    done when each has a value or a check for the subject on the date afterwards."""
    env = os.environ | {"STATED_DB": str(db_path), "STATED_AS_OF": day, "STATED_FETCH": "0",
                        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    documents = _new_documents(db_path, definitions, subject_id, day, forms, items)
    subject = _named(db_path, subject_id, subject, day)
    prompt = _prompt(definitions, subject_id, subject, day, author, documents,
                     _latest_values(db_path, definitions, subject_id, day),
                     _standing_members(db_path, definitions, subject_id, day))
    calls = []
    while True:
        try:
            with tempfile.TemporaryDirectory() as folder:
                reply = _invoke(harness, calls, prompt, cwd=folder, env=env,
                                writable=(db_path.parent,), timeout=minutes * 60)
            detail = reply.strip()
            break
        except UsageLimit as limit:
            _sleep(limit.resets_at - time.time() + 30 if limit.resets_at and limit.resets_at > time.time()
                   else RETRY_MINUTES * 60)
        except HarnessError as error:
            detail = f"The session failed: {error}"
            break
    with RecordStore(db_path, as_of=day) as db:
        undone = [d.key for d in definitions
                  if db.pending_work(d.id, [subject_id], start=day, end=day).total]
    if undone and not detail.startswith("The session failed"):
        detail = f"The session ended without a value or a check for {', '.join(undone)} on {day}: {detail}"
    return SessionResult(subject_id, subject, day, tuple(d.key for d in definitions), not undone, detail[:2000],
                         True, tuple(calls))


def _latest_values(db_path: Path, definitions, subject_id: str, day: str) -> list:
    """Each definition's latest value about the subject as the date sees it, or None, in the definitions' order."""
    from .features import _latest
    with RecordStore(db_path, as_of=day) as db:
        return [_latest(db, definition.id, subject_id) for definition in definitions]


def _is_set(definition) -> bool:
    """Whether a definition's value is a set over a closed list: a number with categories (docs/map.md)."""
    return definition.type == "number" and definition.categories is not None


def _standing_members(db_path: Path, definitions, subject_id: str, day: str) -> dict:
    """For each definition whose value is a set, its members standing about the subject as the date sees it."""
    from .relationships import members
    with RecordStore(db_path, as_of=day) as db:
        return {d.id: members(db, d.id, subject_id) for d in definitions if _is_set(d)}


def _set_block(definition, subject_id: str, standing: list) -> str:
    """What a session needs to write a set: its list, the members standing, and the shape of a member."""
    held = "\n".join(f"- {m['member']}: Variable {m['id']}, as of {m['as_of']}, value {json.dumps(m.get('value'))}"
                     for m in standing) or "none"
    member = {"ref": "m1", "kind": "Variable", "text": "WHAT THE SHARE RESTS ON",
              "attributes": {"set": definition.id, "kind": definition.key, "key": f"{definition.key}:MEMBER",
                             "member": "MEMBER", "value": "VALUE"} | ({"units": definition.units} if definition.units else {}),
              "citations": [{"source_id": "SOURCE_ID", "quote": "THE PASSAGE, EXACTLY"}]}
    return (f"{definition.key} is a set. Its value is the total its members cover together, and each member is one "
            f"of: {', '.join(definition.categories)}.\nMembers standing about the subject:\n{held}\n"
            "When the members change, write them in the same `contribute` call as the value, and the value as "
            f"their sum. A member's record, linked `about` the subject:\n{json.dumps(member)}\n"
            f"{json.dumps({'from_id': 'm1', 'to_id': subject_id, 'relation': 'about'})}\n"
            "Write a member only where it is new or its value changed. One that stands is written again as a new "
            "record linked `updates` its Variable above; one that has ended is such a record with `\"retired\": true` "
            "and a null value. Leave the others as they are: they still stand and still count in the sum. A member "
            "needs no Finding of its own, since it carries its citation. If every member stands as it is and the "
            "total is the same, write nothing, even after reading a newer report: confirm the value instead.")


def _value_type(definition) -> str:
    if definition.type == "category":
        return "category, one of " + ", ".join(definition.categories or ())
    limits = [f"{name} {limit}" for name, limit in (("min", definition.min), ("max", definition.max))
              if limit is not None]
    return definition.type + "".join(f", {part}" for part in
                                     ([f"units {definition.units}"] if definition.units else []) + limits)


# What a session needs to know to read a long filing with nothing but `stated`: a headless run allows no other
# shell command, and a whole annual report is more than one command's output can return.
READING = ("Run every command as `stated ...` by itself, with no path or variable in front and no pipe or second "
           "command after it: a run allows nothing else in the shell, so a document cannot be saved and searched "
           "there. A filing can be several hundred thousand bytes, more than one command returns, so read a long "
           "one in parts: `stated locate SOURCE_ID \"WORDS\"` gives the byte ranges where exact words stand (try a "
           "heading or a term such as \"Results of Operations\"), and `stated source-text SOURCE_ID --start-byte N "
           "--end-byte M` reads a range, at most 20,000 bytes at a time.")

# Two things the document list already settles, which a session otherwise argues itself out of: the cutoff and
# the subject each document is about are applied by the store before the list is made.
LISTED = ("Every document listed below is about the subject and was public by the cutoff. Do not set one aside "
          "because it carries another name, since a subject is often filed under an older or newer name than "
          "the one above, or because a date printed in it is later than the cutoff.")


def _prompt(definitions, subject_id: str, subject: str, day: str, author: str, documents: str, latest=None,
            standing=None) -> str:
    """Everything a session needs to start reading: each definition in full, its latest value about the subject
    in full or that there is none, the documents to read, and the calls that write or confirm a value, with this
    session's IDs filled in. A session that has to look any of this up spends a model call on each lookup."""
    latest = latest or [None] * len(definitions)
    listed = "\n".join(f"- {d.key} (definition {d.id})" for d in definitions)
    blocks, variables, links = [], [], []
    for definition, value in zip(definitions, latest):
        if value is None:
            held = "Latest value about the subject: none, so write a new Variable."
        else:
            held = (f"Latest value about the subject: Variable {value.id}, as of {value.as_of}, value "
                    f"{json.dumps(value.attributes.get('value'))}, period "
                    f"{json.dumps(value.attributes.get('period'))}. Its text: {' '.join(value.text.split())}")
        blocks.append(f"### {definition.key}\nValue type: {_value_type(definition)}.\n{held}\n"
                      f"Instructions:\n{definition.instructions.strip()}"
                      + (f"\n{_set_block(definition, subject_id, (standing or {}).get(definition.id, []))}"
                         if _is_set(definition) else ""))
        attributes = {"feature": definition.id, "key": definition.key, "value": "VALUE"} | (
            {"units": definition.units} if definition.units else {}) | {"period": "PERIOD"}
        variables.append(json.dumps({"ref": definition.key, "kind": "Variable", "text": "WHAT THE READING RESTS ON",
                                     "attributes": attributes}))
        links.append(json.dumps({"from_id": definition.key, "to_id": subject_id, "relation": "about"}))
        links.append(json.dumps({"from_id": definition.key, "to_id": "FINDING_REF", "relation": "depends_on"}))
        if value is not None:
            links.append(json.dumps({"from_id": definition.key, "to_id": value.id, "relation": "updates"}))
    confirm = [f"stated confirm {value.id} --input - <<< '{json.dumps({'author_id': author})}'"
               for value in latest if value is not None]
    writing = (
        "Write new values in one `stated contribute --input -` call that holds the Findings you read them from, "
        "each with `attributes` {\"basis\": \"disclosed\" or \"inference\"} and `citations` [{\"source_id\", "
        "\"quote\"}] quoting the passage exactly, and every new Variable with its links. The whole call commits or "
        f"nothing does. Its shape, with this session's IDs:\n{{\"author_id\": {json.dumps(author)},\n \"records\": "
        "[FINDINGS,\n  " + ",\n  ".join(variables) + "],\n \"links\": [FINDING LINKS about THE ENTITY,\n  "
        + ",\n  ".join(links) + "]}\nA `value` is JSON of the feature's type, or null."
        + ("\nTo confirm a latest value whose reading is unchanged, do not write it again:\n" + "\n".join(confirm)
           if confirm else ""))
    return (f"Use the stated-state skill for each feature below. This session is at the cutoff "
            f"{day}: every `stated` command reads and writes as of that date.\n\n"
            f"Subject: {subject} (Entity {subject_id}).\nFeatures:\n{listed}\n\n"
            "Each feature's definition and its latest value about the subject follow in full. They and the "
            "document list below are current as of this session, so do not look them up again; start by reading "
            "the documents." + (" `search-documents` is off in this run: read each document with `source-text`."
                                 if reranker_off() else "") + " " + LISTED + " " + READING + "\n\n" + "\n\n".join(blocks)
            + f"\n\n{documents}\n\n{writing}\n\n"
            f"For each feature, write its value for this subject as of {day}, or, if its latest value still holds, "
            f"confirm it. Use author_id \"{author}\". Finish with one line per feature: its key, then the value's "
            f"ID and value, or the confirmed value's ID.")
