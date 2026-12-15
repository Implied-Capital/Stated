"""Python entry point for scalar features over company filings."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
import json
import os
from pathlib import Path
import re
import sys

from .feature_runs import FeatureRun, _single
from .features import _day, check_value
from .filing_search import FilingSearch
from .harness import ClaudeCode
from .single_reading import evidence
from .store import RecordStore, _names


def _pandas():
    try:
        import pandas as pd
    except ImportError as error:
        raise ImportError("Install Stated with the features extra or install pandas.") from error
    return pd


def _today():
    return datetime.now(UTC).date().isoformat()


def _workspace(db):
    from .pull import start_from_catalog

    if os.environ.get("STATED_AS_OF") or os.environ.get("STATED_READ_ONLY") == "1":
        raise ValueError("Start feature work outside a fixed-cutoff or read-only session")
    path = db or os.environ.get("STATED_DB")
    if not path:
        local = Path("research.sqlite")
        path = local if local.is_file() else Path.home() / "Stated" / local
    path = Path(path).expanduser().resolve()
    if not path.exists():
        print(f"Downloading the Stated filing catalog to {path}", file=sys.stderr)
        path.parent.mkdir(exist_ok=True, parents=True)
        start_from_catalog(path, layer="fund")
    return path


def _cik(value):
    text = str(value).strip()
    if not re.fullmatch("[0-9]{1,10}", text):
        raise ValueError(f"Expected a numeric SEC CIK, got {value!r}")
    return text.zfill(10)


def _companies(store, tickers, ciks):
    """Resolve selectors once from the latest visible labels. All later joins use stable IDs."""
    if (tickers is None) == (ciks is None):
        raise ValueError("Supply tickers or ciks")
    if tickers is not None:
        wanted = [v.strip().upper() for v in _names(tickers, "tickers")]
    else:
        wanted = [_cik(v) for v in ([ciks] if isinstance(ciks, (str, int)) else ciks)]
    if not wanted:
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
            if key in matches:
                matches[key].append((identity, company, cik))
    result = {}
    for label, found in matches.items():
        if len(found) != 1:
            raise ValueError(f"{label} matched {len(found)} companies as of {store.as_of}. "
                             "Check the date and the SEC CIK.")
        identity, name, cik = found[0]
        result[identity] = {"company": name, "cik": cik}
    return result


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
    return {definition.key: answer["value"], "explanation": answer.get("text") or "No matching filing.",
            "evidence": citations}


@dataclass(frozen=True)
class Feature:
    """A typed question about the newest matching filing at each cutoff."""

    name: str
    question: str
    type: type
    units: str | None = None
    min: float | None = None
    max: float | None = None
    categories: tuple[str, ...] | None = None
    forms: tuple[str, ...] = ("10-K", "10-Q")
    db: str | Path | None = None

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
        object.__setattr__(self, "forms", _names(self.forms, "forms"))
        with RecordStore(":memory:") as store:
            store.define_feature(**self._spec())

    def _spec(self):
        kind = {bool: "boolean", int: "count", float: "number", str: "category", date: "date"}
        return dict(key=self.name, instructions=self.question, type=kind[self.type], units=self.units,
                    min=self.min, max=self.max, categories=self.categories, author_id="stated-python")

    def _frame(self, rows, usage):
        pd = _pandas()
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        dtype = {bool: "boolean", int: "Int64", float: "Float64", str: "category", date: "string"}
        df[self.name] = df[self.name].astype(dtype[self.type])
        df.attrs["usage"] = usage
        return df

    def preview(self, tickers=None, *, ciks=None, as_of=None):
        """Read one cutoff with checked citations. Drafts leave no definitions or values behind."""
        _pandas()
        day = _day(as_of if as_of is not None else _today(), "as_of")
        path = _workspace(self.db)
        with RecordStore(path, as_of=day, read_only=True) as store:
            companies = _companies(store, tickers, ciks)
        with RecordStore(":memory:") as draft:
            definition = draft.define_feature(**self._spec())
        search, harness = FilingSearch.configured(), ClaudeCode()
        rows, results = [], []

        def capture(store, definition, identity, excerpts, answer, author):
            rows.append({**companies[identity], "date": day, **_preview(store, definition, excerpts, answer)})
            return "preview"

        for identity, info in companies.items():
            results.append(_single(path, [definition], identity, info["company"], day, harness,
                                   definition.author_id, 20, self.forms, (), filing_search=search, preview=capture))
        return self._frame(rows, FeatureRun((self.name,), tuple(results), 0).usage)
