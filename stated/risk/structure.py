"""Switchable revenue and named counterparty loadings for a dated risk panel."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime

import numpy as np

from .panel import _specs
from ..analytics.exposures import exposures
from ..features import _available, _values
from ..analytics.market import Decision, _before
from ..features.relationships import _members
from ..features.imported import _entities


def _extend(panel, names, block, build, component):
    if not names or len(set(names)) != len(names) or set(names).intersection(panel.factors):
        raise ValueError("supply new, distinct factors")
    sessions = []
    for session in panel.sessions:
        info = session.diagnostics.copy()
        for key in ("readings", "missing"):
            info[key] = dict(info.get(key, {}))
            info[key].update({name: {} for name in names})
        x = np.zeros((len(session.securities), len(names)))
        build(session, info, x)
        sessions.append(replace(session, exposures=np.column_stack((session.exposures, x)), diagnostics=info))
    return panel.extend(component, sessions=tuple(sessions), factors=panel.factors + tuple(names),
                        blocks=panel.blocks + (block,) * len(names))


def revenue(store, panel, lines, *, similarity=False):
    """Add raw revenue shares or unit vectors for cosine similarity, leaving prior controls in place."""
    if not lines or any(not spec.member or spec.scale != 1 for spec in lines.values()):
        raise ValueError("choose unscaled revenue members")
    if len({spec.feature for spec in lines.values()}) != 1 or len(set(lines.values())) != len(lines):
        raise ValueError("choose distinct lines from one definition")
    prefix = "similarity:" if similarity else "revenue:"
    names = [prefix + label for label in lines]
    decisions = [Decision(s.close[:10], security, issuer, 0, "", s.close, None, None, None)
                 for s in panel.sessions for security, issuer in zip(s.securities, s.diagnostics["issuers"], strict=True)]
    columns = [iter(exposures(store, spec, decisions)) for spec in lines.values()]

    def build(session, info, x):
        for row, security in enumerate(session.securities):
            complete = True
            for col, (name, values) in enumerate(zip(names, columns)):
                item = next(values)
                if item.reason:
                    info["missing"][name][security] = item.reason
                    complete = False
                    continue
                x[row, col] = item.value
                info["readings"][name][security] = item.member_id or item.reading_id
            if (x[row] < 0).any() or x[row].sum() > 1.005:
                raise ValueError("invalid revenue shares")
            if similarity:
                length = np.linalg.norm(x[row])
                if complete and length:
                    x[row] /= length
                else:
                    x[row] = 0
                    for name in names:
                        info["missing"][name].setdefault(security, "incomplete_or_empty_mix")

    component = {"kind": "similarity" if similarity else "revenue", "columns": _specs(store, names, lines.values())}
    return _extend(panel, names, "peers" if similarity else "industry", build, component)


@dataclass(frozen=True)
class Pair:
    subject: str
    other: str


def _pairs(store, feature, identity, pairs):
    return {"kind": feature, "definition_id": store.read_feature(feature).id, "identity": identity,
            "pairs": {key: asdict(pair) for key, pair in pairs.items()}}


def _relationships(store, feature, identity):
    """Select the latest eligible complete disclosure, including the latest explicit retirement."""
    if identity.lower() in ("ticker", "tickers"):
        raise ValueError("use a stable issuer identity")
    index = _entities(store, [identity])
    definition = store.read_feature(feature)
    history = {}
    for subject, _, head, day, _ in _values(store, definition.id):
        history.setdefault(subject, []).append((day, head))
    cache = {}

    def lookup(session, pair, kind):
        day = session.close[:10]
        if store.as_of and day > store.as_of:
            raise ValueError("forecast after the store cutoff")
        ids, rows = [], []
        for issuer in (pair.subject, pair.other):
            matches = [i for i, stamp in index.get((issuer,), ()) if stamp <= day]
            positions = [i for i, name in enumerate(session.diagnostics["issuers"]) if name == issuer]
            if len(matches) != 1 or len(positions) != 1:
                return None, "unmatched_or_ambiguous_endpoint"
            ids.append(matches[0])
            rows.append(positions[0])
        subject, other = ids
        for date, head in reversed(history.get(subject, ())):
            if date > day:
                continue
            if head not in cache:
                known = _available(store, store._record_key(head), date)
                lines = _members(store, definition.id, store._record_key(subject), ended=True, as_of=date)
                cache[head] = known, {line["key"]: line for line in lines}
            known, members = cache[head]
            if not known:
                return None, "unknown_availability"
            if not _before(known, datetime.fromisoformat(session.close)):
                continue
            member = members.get(kind + ":" + other)
            if not member or member.get("retired"):
                return None, "no_active_link"
            return (*rows, member), None
        return None, "no_eligible_reading"

    return lookup


def customers(store, panel, pairs: dict[str, Pair], *, identity="id"):
    """A common loading on a named customer's returns and its supplier's disclosed revenue fraction."""
    lookup = _relationships(store, "customer_concentration", identity)
    names = ["customer:" + key for key in pairs]
    if len(set(pairs.values())) != len(pairs) or any(p.subject == p.other for p in pairs.values()):
        raise ValueError("choose distinct directed pairs of different issuers")

    def build(session, info, x):
        for column, (name, pair) in enumerate(zip(names, pairs.values())):
            match, reason = lookup(session, pair, "customer")
            if match:
                supplier, customer, member = match
                share = member.get("value")
                if not member.get("named") or share is None or not 0 <= share <= 1:
                    reason = "unknown_named_share"
                elif not share:
                    reason = "zero_share"
            if reason:
                for i, issuer in enumerate(info["issuers"]):
                    if issuer in (pair.subject, pair.other):
                        info["missing"][name][session.securities[i]] = reason
                continue
            x[supplier, column], x[customer, column] = share, 1
            for i in (supplier, customer):
                info["readings"][name][session.securities[i]] = member["id"]

    component = _pairs(store, "customer_concentration", identity, pairs)
    return _extend(panel, names, "peers", build, component)
