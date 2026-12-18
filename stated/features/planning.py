"""Plan a feature run without writing values or opening reader sessions."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re

from ..utils.dates import _day, _today
from ..utils.frames import _cik, _pandas
from ..storage.store import RecordStore, _names
from ..storage.workspace import _workspace
from .definitions import FeatureDefinition, _completed_dates, _latest, scheduled_dates


def resolve_companies(store, tickers, ciks, *, catalog=False, subjects=None):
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
        companies = resolve_companies(store, tickers, ciks, catalog=universe == "catalog", subjects=subjects)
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
    companies = resolve_companies(store, None, membership)
    return companies, {key: membership[row["cik"]] for key, row in companies.items()}


def prior_reading(store, definition, subject_id, day):
    """The latest value before this cutoff and the check that governs its expiry."""
    latest = _latest(store, definition.id, subject_id, before=day)
    if latest is None:
        return None, None, None
    check = store._db.execute(
        "SELECT as_of, expires FROM feature_checks WHERE value_key = ? AND as_of < ? ORDER BY as_of DESC LIMIT 1",
        (store._record_key(latest.id), day)).fetchone()
    read_on, expires = check or (latest.as_of, latest.attributes.get("expires"))
    return latest, read_on, expires


def needs_reading(day, published, read_on, expires):
    """A saved reading stands until a newer publication or the first day of expiry."""
    return (read_on is None or (published is not None and published > read_on)
            or (expires is not None and expires <= day))


def _publications(store, subject_id, forms, document_type):
    """Scan once per subject. A captured document can become visible after publication."""
    where, args = store._source_scope(subject_id, forms, (), document_type)
    visible = "max(rv.visible_from, a.as_of)" if document_type else "rv.visible_from"
    return store._db.execute(
        f"""SELECT {visible}, substr(json_extract(r.attributes, '$.published'), 1, 10)
            FROM records r JOIN links a ON a.from_key = r.record_key
            JOIN record_visibility rv ON rv.record_key = r.record_key
            WHERE {where} ORDER BY 1""", args)


@dataclass(frozen=True)
class RunPlan:
    path: Path
    definition: FeatureDefinition | None
    companies: dict[str, dict[str, str]]
    dates: dict[str, set[str] | frozenset[str]]
    every: str
    days: list[str]
    forms: tuple[str, ...]
    document_type: str | None

    @property
    def scheduled(self):
        return sum(map(len, self.dates.values()))

    def pending(self):
        """Count missing cutoffs separately from expected reader calls."""
        last = self.days[-1]
        pending = readings = 0
        with RecordStore(self.path, as_of=last, read_only=True) as store:
            for subject, selected in self.dates.items():
                done = _completed_dates(store, self.definition, subject, last) if self.definition else set()
                missing = sorted(selected - done)
                pending += len(missing)
                if missing:
                    readings += self._readings(store, subject, missing, sorted(done))
        return pending, readings

    def _readings(self, store, subject, missing, done):
        publications = _publications(store, subject, self.forms, self.document_type)
        source = next(publications, None)
        published = read_on = expires = None
        readings = 0
        for day in missing:
            while source and source[0] <= day:
                if source[1] and (published is None or source[1] > published):
                    published = source[1]
                source = next(publications, None)

            # Seed each gap from saved work, including checks outside the selection.
            prior = bisect_left(done, day)
            if prior and (read_on is None or done[prior - 1] > read_on):
                _, read_on, expires = prior_reading(store, self.definition, subject, day)
            if needs_reading(day, published, read_on, expires):
                if published is not None:
                    readings += 1
                # A future answer's expiry is unknown. No document means a saved null.
                expires = None
            read_on = day
        return readings


def plan_run(feature, *, tickers=None, ciks=None, universe=None, subjects=None, start, end, frequency) -> RunPlan:
    """Validate the selection and any saved schedule without persisting a new definition."""
    _pandas()
    start = _day(start, "start")
    end = _day(_today() if end is None else end, "end")
    if end > _today():
        raise ValueError("end must not be in the future")
    every, days = _schedule(start, end, frequency)
    path = _workspace(feature.db, create=feature.documents is None)
    with RecordStore(path, as_of=end, read_only=True) as store:
        companies, dates = _universe(store, tickers, ciks, universe, days, subjects)
        try:
            definition = store.read_feature(feature.name)
        except KeyError:
            definition = None
        if definition:
            if not feature._matches(definition):
                raise ValueError(f"{feature.name} is already defined differently. Choose a new feature name.")
            if definition.every is not None:
                anchor = min(definition.start, days[0])
                if definition.every != every or scheduled_dates(every, anchor, start, end) != days or (
                        definition.start not in scheduled_dates(every, anchor, definition.start, definition.start)):
                    raise ValueError(f"{feature.name} has a different schedule. Choose a new feature name.")
    return RunPlan(path, definition, companies, dates, every, days, feature.forms, feature._document_type)
