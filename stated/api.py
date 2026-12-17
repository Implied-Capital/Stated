"""Python entry point for scalar features over dated documents."""

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
import json
import os
from pathlib import Path
import re
import sys
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING

from .derived import Operand, from_table, saved, saved_rows, shares
from .feature_runs import FeatureRun, SessionResult, _single, run_features
from .features import _day, _missing_dates, check_value, scheduled_dates, table
from .filing_search import FilingSearch, LocalSearch
from .harness import ClaudeCode
from .single_reading import evidence
from .store import RecordStore, _names

if TYPE_CHECKING:
    from .documents import Documents


def _pandas():
    import pandas as pd
    return pd


def _today():
    return datetime.now(UTC).date().isoformat()


def _duration(seconds):
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes / 60:.1f} h"


def _workspace(db, *, create=True):
    from .pull import start_from_catalog

    if os.environ.get("STATED_AS_OF") or os.environ.get("STATED_READ_ONLY") == "1":
        raise ValueError("Start feature work outside a fixed-cutoff or read-only session")
    path = db or os.environ.get("STATED_DB")
    if not path:
        local = Path("research.sqlite")
        path = local if local.is_file() else Path.home() / "Stated" / local
    path = Path(path).expanduser().resolve()
    if not path.exists():
        if not create:
            raise ValueError(f"No research file at {path}. Import documents or run a feature first.")
        print(f"Downloading the Stated filing catalog to {path}", file=sys.stderr)
        path.parent.mkdir(exist_ok=True, parents=True)
        start_from_catalog(path, layer="fund")
    return path


def _cik(value):
    text = str(value).strip()
    if not re.fullmatch("[0-9]{1,10}", text):
        raise ValueError(f"Expected a numeric SEC CIK, got {value!r}")
    return text.zfill(10)


def _companies(store, tickers, ciks, *, catalog=False, subjects=None):
    """Resolve selectors once from the latest visible labels. All later joins use stable IDs."""
    if subjects is not None:
        if tickers is not None or ciks is not None or catalog:
            raise ValueError("Choose subjects, tickers or ciks")
        wanted = set(_names(subjects, "subjects"))
        result = {}
        for identity, name, label in store._db.execute(
                f"""SELECT e.id, e.text, json_extract(e.attributes, '$.subject') FROM records e
                    WHERE e.kind = 'Entity' AND {store._seen('e')}"""):
            if isinstance(label, str) and label in wanted:
                result[identity] = {"company": name, "subject": label}
        if not wanted or len(result) != len(wanted) or {r["subject"] for r in result.values()} != wanted:
            raise ValueError("Each subject must identify one imported entity")
        return result
    if not catalog and (tickers is None) == (ciks is None):
        raise ValueError("Supply tickers or ciks, or subjects for local documents")
    if catalog:
        wanted = []
    elif tickers is not None:
        wanted = [v.strip().upper() for v in _names(tickers, "tickers")]
    else:
        wanted = [_cik(v) for v in ([ciks] if isinstance(ciks, (str, int)) else ciks)]
    if not wanted and not catalog:
        raise ValueError("Select at least one company")
    matches = {name: [] for name in wanted}
    labels = "NULL"
    if tickers is not None:
        labels = f"""(SELECT json_extract(f.attributes, '$.tickers') FROM links a
            JOIN records f ON f.record_key = a.from_key
            WHERE a.to_key = e.record_key AND a.relation = 'about' AND f.kind = 'Source'
              AND json_type(f.attributes, '$.tickers') = 'array' AND {store._seen('a', link=True)}
            ORDER BY json_extract(f.attributes, '$.published') DESC, f.record_key DESC LIMIT 1)"""
    for identity, company, cik, symbols in store._db.execute(
            f"""SELECT e.id, e.text, json_extract(e.attributes, '$.cik'), {labels}
                FROM records e WHERE e.kind = 'Entity' AND {store._seen('e')}"""):
        if not re.fullmatch("[0-9]{1,10}", str(cik)):
            continue
        cik = _cik(cik)
        keys = {str(s).upper() for s in json.loads(symbols or "[]")} if tickers is not None else {cik}
        for key in keys:
            if catalog or key in matches:
                matches.setdefault(key, []).append((identity, company, cik))
    result = {}
    for label, found in matches.items():
        if len(found) != 1:
            raise ValueError(f"{label} matched {len(found)} companies as of {store.as_of}. "
                             "Check the date and the SEC CIK.")
        identity, name, cik = found[0]
        result[identity] = {"company": name, "cik": cik}
    if not result:
        raise ValueError("No companies with SEC CIKs in this workspace")
    return result



def _schedule(start, end, frequency):
    every = {"quarterly": "quarter", "monthly": "month", "weekly": "week", "daily": "day"}.get(frequency)
    if not every:
        raise ValueError("frequency must be quarterly, monthly, weekly or daily")
    anchor = {"quarter": start[:4] + "-03-31", "month": start[:4] + "-01-31"}.get(every, start)
    days = scheduled_dates(every, anchor, start, end)
    if not days:
        raise ValueError(f"No {frequency} cutoffs between {start} and {end}")
    return every, days


def _universe(store, tickers, ciks, universe, days, subjects=None):
    if universe is not None and (tickers is not None or ciks is not None or subjects is not None):
        raise ValueError("Choose just one of tickers, ciks, subjects or universe")
    if universe is None or isinstance(universe, str):
        if universe is not None and universe != "catalog":
            raise ValueError("Supply dated membership with date and cik columns. "
                             "The catalog does not include historical index membership.")
        companies = _companies(store, tickers, ciks, catalog=universe == "catalog", subjects=subjects)
        return companies, dict.fromkeys(companies, frozenset(days))
    if not isinstance(universe, _pandas().DataFrame) or not {"date", "cik"} <= set(universe.columns):
        raise ValueError("universe must be a DataFrame with date and cik columns")
    membership, allowed = {}, set(days)
    for day, issuer in universe[["date", "cik"]].itertuples(index=False, name=None):
        day = day.strftime("%Y-%m-%d") if isinstance(day, date) else _day(day, "date")
        if day in allowed:
            membership.setdefault(_cik(issuer), set()).add(day)
    if not membership:
        raise ValueError("No membership rows match the scheduled cutoffs")
    companies = _companies(store, None, membership)
    return companies, {key: membership[row["cik"]] for key, row in companies.items()}


def _preview(store, definition, excerpts, answer):
    check_value({"key": definition.key, **answer}, definition)
    citations = evidence(store, excerpts, answer)
    for citation in citations:
        source = store.read(citation["source_id"])
        if "end_byte" not in citation:
            citation["end_byte"] = citation["start_byte"] + len(citation["quote"].encode())
        citation["quote"] = store.read_source_text(source.id, start_byte=citation["start_byte"],
                                                   end_byte=citation["end_byte"])
        citation.update(source=source.text, published=source.attributes.get("published"),
                        url=source.attributes.get("url"))
    return [{definition.key: answer["value"], "explanation": answer.get("text") or "No matching document.",
             "evidence": citations}]


@dataclass(frozen=True)
class Feature(Operand):
    """A typed question about the newest matching document at each cutoff."""

    name: str
    question: str
    type: type
    units: str | None = None
    min: float | None = None
    max: float | None = None
    categories: tuple[str, ...] | None = None
    forms: tuple[str, ...] | None = None
    db: str | Path | None = None
    documents: "Documents | None" = field(default=None, kw_only=True)
    _selection: tuple | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not re.fullmatch("[a-z][a-z0-9_]*", self.name) or self.name in (
                "company", "cik", "date", "evidence", "explanation", "subject", "subject_id"):
            raise ValueError("Choose a non-reserved lowercase feature name, such as pricing_power")
        if self.type not in (bool, int, float, str, date):
            raise ValueError("Use bool, int (count), float, date or str with categories")
        if self.type is not str and self.categories is not None:
            raise ValueError("Only str features have categories")
        if self.categories is not None:
            object.__setattr__(self, "categories", _names(self.categories, "categories"))
        if self.documents is not None:
            from .documents import Documents
            if not isinstance(self.documents, Documents) or self.forms is not None or self.db is not None:
                raise ValueError("Supply a Documents collection instead of forms or db")
            object.__setattr__(self, "db", self.documents.db)
            object.__setattr__(self, "forms", ())
        else:
            forms = ("10-K", "10-Q") if self.forms is None else _names(self.forms, "forms")
            object.__setattr__(self, "forms", forms)
        with RecordStore(":memory:") as store:
            store.define_feature(**self._spec())

    saved = staticmethod(saved)
    from_table = staticmethod(from_table)
    shares = staticmethod(shares)

    def _rows(self, end):
        return saved_rows(self.name, self.db, end, expected=self)

    @property
    def _document_type(self):
        return self.documents.document_type if self.documents else None

    def _spec(self):
        kind = {bool: "boolean", int: "count", float: "number", str: "category", date: "date"}
        instructions = self.question
        if self.documents and isinstance(instructions, str) and instructions.strip():
            instructions += "\n\nRead the latest document of type " + json.dumps(self._document_type) + "."
        elif self.forms != ("10-K", "10-Q") and isinstance(instructions, str) and instructions.strip():
            instructions += "\n\nRead the latest matching filing (" + (", ".join(self.forms) or "all forms") + ")."
        return dict(key=self.name, instructions=instructions, type=kind[self.type], units=self.units,
                    min=self.min, max=self.max, categories=self.categories, author_id="stated-python")

    def _matches(self, definition):
        return not definition.formula and all(getattr(definition, key) == value
                                              for key, value in self._spec().items() if key != "author_id")

    def _frame(self, rows, usage):
        pd = _pandas()
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        dtype = {bool: "boolean", int: "Int64", float: "Float64", str: "category", date: "string"}
        df[self.name] = df[self.name].astype(dtype[self.type])
        df.attrs["usage"] = usage
        return df

    def preview(self, tickers=None, *, ciks=None, subjects=None, as_of=None):
        """Read one cutoff with checked citations. Drafts leave no definitions or values behind."""
        return self._frame(*self._preview(tickers, ciks, as_of, _preview, subjects))

    def _preview(self, tickers, ciks, as_of, project, subjects=None):
        _pandas()
        day = _day(as_of if as_of is not None else _today(), "as_of")
        if day > _today():
            raise ValueError("as_of must not be in the future")
        path = _workspace(self.db, create=self.documents is None)
        with RecordStore(path, as_of=day, read_only=True) as store:
            companies = _companies(store, tickers, ciks, subjects=subjects)
        with RecordStore(":memory:") as draft:
            definition = draft.define_feature(**self._spec())
        search = LocalSearch() if self.documents else FilingSearch.configured()
        harness = ClaudeCode()
        rows, results = [], []

        def capture(store, definition, identity, excerpts, answer, author):
            rows.extend(dict(companies[identity], date=day, **r)
                        for r in project(store, definition, excerpts, answer))
            return "preview"

        for identity, info in companies.items():
            results.append(_single(path, [definition], identity, info["company"], day, harness,
                                   definition.author_id, 20, self.forms, (), filing_search=search, preview=capture,
                                   document_type=self._document_type))
        return rows, FeatureRun((self.name,), tuple(results), 0).usage

    def _plan(self, tickers, ciks, universe, start, end, frequency, subjects=None):
        _pandas()
        start = _day(start, "start")
        end = _day(_today() if end is None else end, "end")
        if end > _today():
            raise ValueError("end must not be in the future")
        every, days = _schedule(start, end, frequency)
        path = _workspace(self.db, create=self.documents is None)
        with RecordStore(path, as_of=end, read_only=True) as store:
            companies, dates = _universe(store, tickers, ciks, universe, days, subjects)
            try:
                definition = store.read_feature(self.name)
            except KeyError:
                definition = None
            if definition:
                if not self._matches(definition):
                    raise ValueError(f"{self.name} is already defined differently. Choose a new feature name.")
                if definition.every is not None:
                    anchor = min(definition.start, days[0])
                    if definition.every != every or scheduled_dates(every, anchor, start, end) != days or (
                            definition.start not in scheduled_dates(every, anchor, definition.start, definition.start)):
                        raise ValueError(f"{self.name} has a different schedule. Choose a new feature name.")
        return path, definition, companies, dates, every, days

    def _pending(self, path, definition, dates, last):
        """Cutoffs still without a value, and how many of them bring a document the last cutoff had not seen."""
        readings = pending = 0
        with RecordStore(path, as_of=last, read_only=True) as store:
            for identity, selected in dates.items():
                missing = set(_missing_dates(store, definition, identity, last, selected)) if definition else selected
                pending += len(missing)
                if not missing:
                    continue
                where, args = store._source_scope(identity, self.forms, (), self._document_type)
                published = sorted(row[0] for row in store._db.execute(
                    f"""SELECT substr(json_extract(r.attributes, '$.published'), 1, 10) FROM records r
                        JOIN links a ON a.from_key = r.record_key WHERE {where}""", args) if row[0])
                previous = 0
                for day in sorted(selected):
                    latest = bisect_right(published, day)
                    if day in missing and latest > previous:
                        readings += 1
                    previous = latest
        return pending, readings

    def estimate(self, tickers=None, *, ciks=None, subjects=None, universe=None, start, end=None,
                 frequency="quarterly", sample=None):
        """Count remaining dates and distinct latest documents. A preview supplies observed reader cost."""
        path, definition, companies, dates, _, days = self._plan(tickers, ciks, universe, start, end, frequency, subjects)
        pending, readings = self._pending(path, definition, dates, days[-1])
        cost = None
        if sample is not None:
            if (not isinstance(sample, _pandas().DataFrame) or "usage" not in sample.attrs
                    or (self.name not in sample and sample.attrs.get("feature") != self.name)):
                raise ValueError("Pass the result of this feature's preview as sample")
            usage = sample.attrs["usage"]
            if usage["calls"] and usage["total_cost_usd"] is not None:
                cost = readings * usage["total_cost_usd"] / usage["calls"]
        return dict(companies=len(companies), scheduled=sum(map(len, dates.values())), pending=pending,
                    estimated_readings=readings, estimated_reader_usd=cost)

    def run(self, tickers=None, *, ciks=None, subjects=None, universe=None, start, end=None, frequency="quarterly",
            workers=4, progress=True):
        """Resume missing cutoffs and return one row per selected issuer and date."""
        path, definition, companies, dates, days, usage = self._execute(
            tickers, ciks, universe, start, end, frequency, workers, progress, subjects)
        with RecordStore(path, as_of=days[-1], read_only=True) as store:
            data = table(store, [definition.id], companies, start=days[0], end=days[-1], every="day",
                         subject_dates=dates)
        rows = [{**companies[row[0]], **dict(zip(data.columns[2:], row[2:], strict=True))} for row in data.rows]
        frame = self._frame(rows, usage)
        for suffix in ("as_of", "checked", "available"):
            key = f"{self.name}_{suffix}"
            frame[key] = _pandas().to_datetime(frame[key], utc=suffix == "available", format="ISO8601")
        # Selection for the local viewer only. Readings always come from the graph.
        object.__setattr__(self, "_selection", (path, definition.id, dates))
        return frame

    def _execute(self, tickers, ciks, universe, start, end, frequency, workers, progress, subjects=None):
        if type(workers) is not int or not 1 <= workers <= 32:
            raise ValueError("workers must be an integer from 1 to 32")
        path, definition, companies, dates, every, days = self._plan(tickers, ciks, universe, start, end, frequency, subjects)
        with RecordStore(path) as store:
            if not definition:
                definition = store.define_feature(**self._spec())
            if definition.start is None or definition.start > days[0]:
                definition = store.schedule_feature(definition.id, every=every, start=days[0])
        total, readings = self._pending(path, definition, dates, days[-1])

        if progress:
            print(f"{self.name}  {total:,} of {sum(map(len, dates.values())):,} cutoffs pending, "
                  f"about {readings:,} documents to read", file=sys.stderr, flush=True)
        completed, lock, started = 0, Lock(), monotonic()

        def report(result):
            nonlocal completed
            if progress and isinstance(result, SessionResult):
                with lock:
                    completed += int(result.done)
                    if not result.done or completed in (1, total) or completed % max(1, total // 100) == 0:
                        left = (monotonic() - started) / completed * (total - completed) if completed else 0
                        print(f"{self.name}  {completed:,}/{total:,}  {result.subject}  {result.date}"
                              + (f"  about {_duration(left)} left" if result.done and completed < total else "")
                              + ("" if result.done else f"  {result.detail}"), file=sys.stderr, flush=True)

        if total:
            run = run_features(path, [definition.id], companies, harness=ClaudeCode(), workers=workers,
                               start=days[0], end=days[-1], forms=self.forms, subject_dates=dates, on_result=report,
                               document_type=self._document_type)
        else:
            run = FeatureRun((self.name,), (), 0)
        if run.remaining:
            failed = next((s.detail for s in run.sessions if not s.done), "")
            raise RuntimeError(f"Pending dates: {run.remaining}. Rerun to resume. {failed}")
        return path, definition, companies, dates, days, run.usage

    def review(self, *, port=0, open_browser=True, block=True):
        """Open the last completed selection, or all saved readings for this definition in a new session."""
        from .ui.server import run_app
        if self._selection:
            path, identity, dates = self._selection
            path = _workspace(path, create=False)
        else:
            path, identity, dates = _workspace(self.db, create=False), self.name, None
        with RecordStore(path, read_only=True) as store:
            try:
                definition = store.read_feature(identity)
            except KeyError:
                raise ValueError(f"Run {self.name} before opening its review.") from None
            if not self._matches(definition):
                raise ValueError(f"The saved definition of {self.name} differs from this feature.")
        return run_app(path, port=port, open_browser=open_browser, review=(definition.id, dates), block=block)
