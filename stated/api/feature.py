"""Python entry point for scalar features over dated documents."""

from dataclasses import dataclass, field, replace
from datetime import date
import json
from pathlib import Path
import re
import sys
from threading import Lock
from time import monotonic

from ..utils.dates import _day, _today
from .documents import Documents
from ..features import check_value, table
from ..features.derived import Operand, from_table, saved, saved_rows, shares
from ..features.execution import FeatureRun, SessionResult, _single, run_features
from ..features.planning import plan_run, resolve_companies
from ..features.reading import evidence
from ..utils.frames import _pandas
from ..agents.harness import ClaudeCode
from ..retrieval.filing_search import FilingSearch, LocalSearch
from ..storage.store import RecordStore, _names
from ..storage.workspace import _workspace


def _duration(seconds):
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes / 60:.1f} h"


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
    documents: Documents | None = field(default=None, kw_only=True)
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
            companies = resolve_companies(store, tickers, ciks, subjects=subjects)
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

    def estimate(self, tickers=None, *, ciks=None, subjects=None, universe=None, start, end=None,
                 frequency="quarterly", sample=None):
        """Count remaining dates and expected document readings. A preview supplies observed reader cost."""
        plan = plan_run(self, tickers=tickers, ciks=ciks, universe=universe, subjects=subjects,
                        start=start, end=end, frequency=frequency)
        pending, readings = plan.pending()
        cost = None
        if sample is not None:
            if (not isinstance(sample, _pandas().DataFrame) or "usage" not in sample.attrs
                    or (self.name not in sample and sample.attrs.get("feature") != self.name)):
                raise ValueError("Pass the result of this feature's preview as sample")
            usage = sample.attrs["usage"]
            if usage["calls"] and usage["total_cost_usd"] is not None:
                cost = readings * usage["total_cost_usd"] / usage["calls"]
        return dict(companies=len(plan.companies), scheduled=plan.scheduled, pending=pending,
                    estimated_readings=readings, estimated_reader_usd=cost)

    def run(self, tickers=None, *, ciks=None, subjects=None, universe=None, start, end=None, frequency="quarterly",
            workers=4, progress=True):
        """Resume missing cutoffs and return one row per selected issuer and date."""
        plan, usage = self._execute(
            tickers, ciks, universe, start, end, frequency, workers, progress, subjects)
        with RecordStore(plan.path, as_of=plan.days[-1], read_only=True) as store:
            data = table(store, [plan.definition.id], plan.companies, start=plan.days[0], end=plan.days[-1],
                         every="day", subject_dates=plan.dates)
        rows = [{**plan.companies[row[0]], **dict(zip(data.columns[2:], row[2:], strict=True))} for row in data.rows]
        frame = self._frame(rows, usage)
        for suffix in ("as_of", "checked", "available"):
            key = f"{self.name}_{suffix}"
            frame[key] = _pandas().to_datetime(frame[key], utc=suffix == "available", format="ISO8601")
        # Selection for the local viewer only. Readings always come from the graph.
        object.__setattr__(self, "_selection", (plan.path, plan.definition.id, plan.dates))
        return frame

    def _execute(self, tickers, ciks, universe, start, end, frequency, workers, progress, subjects=None):
        if type(workers) is not int or not 1 <= workers <= 32:
            raise ValueError("workers must be an integer from 1 to 32")
        plan = plan_run(self, tickers=tickers, ciks=ciks, universe=universe, subjects=subjects,
                        start=start, end=end, frequency=frequency)
        with RecordStore(plan.path) as store:
            definition = plan.definition or store.define_feature(**self._spec())
            if definition.start is None or definition.start > plan.days[0]:
                definition = store.schedule_feature(definition.id, every=plan.every, start=plan.days[0])
        plan = replace(plan, definition=definition)
        total, readings = plan.pending()

        if progress:
            print(f"{self.name}  {total:,} of {plan.scheduled:,} cutoffs pending, "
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
            run = run_features(plan.path, [definition.id], plan.companies, harness=ClaudeCode(), workers=workers,
                               start=plan.days[0], end=plan.days[-1], forms=plan.forms, subject_dates=plan.dates,
                               on_result=report, document_type=plan.document_type)
        else:
            run = FeatureRun((self.name,), (), 0)
        if run.remaining:
            failed = next((s.detail for s in run.sessions if not s.done), "")
            raise RuntimeError(f"Pending dates: {run.remaining}. Rerun to resume. {failed}")
        return plan, run.usage

    def review(self, *, port=0, open_browser=True, block=True):
        """Open the last completed selection, or all saved readings for this definition in a new session."""
        from ..ui.server import run_app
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
