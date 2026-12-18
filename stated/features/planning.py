"""Plan a feature run without writing values or opening reader sessions."""

from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

from .definitions import FeatureDefinition, _completed_dates, _latest
from ..storage.store import RecordStore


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
