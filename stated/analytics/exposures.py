"""Point-in-time exposures at trading closes. This module never reads returns."""

from dataclasses import dataclass
from datetime import datetime
import json
import math

from ..features import _available, _values
from .market import Decision, _before
from ..features.relationships import _members
from ..features.imported import _entities


@dataclass(frozen=True)
class ExposureSpec:
    feature: str
    identity: str = "id"
    by: str = "issuer_id"
    scale: float = 1.0
    member: str | None = None
    category: str | None = None
    reference: str | None = None


@dataclass(frozen=True)
class Exposure:
    decision: Decision
    definition_id: str
    value: float | None
    reason: str | None
    subject_id: str | None = None
    reading_id: str | None = None
    reading_date: str | None = None
    available: str | None = None
    member_id: str | None = None


def _validate(spec, definition):
    if (spec.by not in ("security_id", "issuer_id") or not isinstance(spec.identity, str)
            or not spec.identity.strip() or spec.identity.lower() in ("ticker", "tickers")):
        raise ValueError("choose issuer_id or security_id and a stable Entity attribute")
    if type(spec.scale) not in (int, float) or not math.isfinite(spec.scale) or spec.scale == 0:
        raise ValueError("give a finite nonzero scale")
    if definition.type == "date":
        raise ValueError("a date is not a numeric exposure")
    if definition.type == "category":
        if (spec.category not in definition.categories or spec.reference not in definition.categories
                or spec.category == spec.reference):
            raise ValueError("choose a category and a distinct reference category")
    elif spec.category is not None or spec.reference is not None:
        raise ValueError("only categorical features take a category and reference")
    if definition.type == "number" and definition.categories:
        if spec.member not in definition.categories:
            raise ValueError("choose a member from the definition")
    elif spec.member is not None:
        raise ValueError("only a set over a closed list takes a member")


def _measure(store, spec, definition, subject, day, value):
    member_id = None
    if value is None:
        return None, "unknown_value", None
    if isinstance(value, list):
        return None, "multiple_periods", None
    if spec.member:
        lines = _members(store, definition.id, store._record_key(subject), as_of=day)
        line = next((line for line in lines if line["member"] == spec.member), None)
        if line is None:
            # A missing line in a partial revenue allocation does not establish zero exposure.
            if definition.key != "business_mix" or value != 1 or not lines:
                return None, "missing_member", None
            value = 0
        else:
            member_id, value = line["id"], line["value"]
            if value is None:
                return None, "unknown_member", member_id
    if spec.category:
        if value not in (spec.category, spec.reference):
            return None, "outside_contrast", None
        value = value == spec.category
    result = value * spec.scale
    if not math.isfinite(result):
        raise ValueError(f"nonfinite scaled exposure for {subject} on {day}")
    return float(result), None, member_id


def exposures(store, spec: ExposureSpec, universe) -> list[Exposure]:
    """One row per decision. Preserve exclusions and select versions using the evidence available at each close."""
    definition = store.read_feature(spec.feature)
    _validate(spec, definition)
    universe = list(universe)
    if not universe:
        return []
    last = max(item.date for item in universe)
    if store.as_of and last > store.as_of:
        raise ValueError("decision after the store cutoff")
    index = _entities(store, [spec.identity])
    needed = {identity for item in universe if not item.excluded
              for identity, _ in index.get((getattr(item, spec.by),), ())}
    history = {}
    for subject, _, identity, day, encoded in _values(store, definition.id):
        if subject in needed and day <= last:
            history.setdefault(subject, []).append((day, identity, encoded))
    availability, measures = {}, {}
    rows = []
    for decision in universe:
        args = decision, definition.id
        if decision.excluded:
            rows.append(Exposure(*args, None, decision.excluded))
            continue
        matches = [subject for subject, visible in index.get((getattr(decision, spec.by),), ())
                   if visible <= decision.date]
        if len(matches) != 1:
            rows.append(Exposure(*args, None, "ambiguous_identity" if matches else "unmatched_identity"))
            continue
        subject, = matches
        close = datetime.fromisoformat(decision.close)
        for day, identity, encoded in reversed(history.get(subject, ())):
            if day > decision.date:
                continue
            if identity not in availability:
                availability[identity] = _available(store, store._record_key(identity), day)
            stamp = availability[identity]
            if stamp is None:
                rows.append(Exposure(*args, None, "unknown_availability", subject, identity, day))
                break
            if not _before(stamp, close):
                continue
            if identity not in measures:
                value = json.loads(encoded).get("value")
                measures[identity] = _measure(store, spec, definition, subject, day, value)
            result, reason, member_id = measures[identity]
            rows.append(Exposure(*args, result, reason, subject, identity, day, stamp, member_id))
            break
        else:
            rows.append(Exposure(*args, None, "no_eligible_reading", subject))
    return rows
