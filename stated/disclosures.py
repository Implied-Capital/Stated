"""Write the changes in one cited customer or acquisition reading at a feature cutoff."""

import math

from .dates import _day
from .features import _latest
from .features.relationships import members


KINDS = {"customer_concentration": "customer", "proposed_acquisitions": "acquisition_target"}


def _customer(attrs, other):
    named = attrs.get("named")
    if type(named) is not bool or (other and not named):
        raise ValueError("an anonymous customer cannot have an identity link")
    if not isinstance(attrs.get("period"), str) or not attrs["period"].strip():
        raise ValueError("give the customer reporting period")
    share = attrs.get("value")
    if share is not None and (type(share) not in (int, float) or not 0 <= share <= 1):
        raise ValueError("give a revenue fraction from zero to one, or null")
    return {"units": "fraction of net revenue"}


def _target(store, attrs, prior, citations):
    status = attrs.get("status")
    if status not in ("proposed", "closed", "terminated"):
        raise ValueError("give the acquisition status")
    announced = _day(attrs.get("announced"), "announced")
    if announced > store.as_of:
        raise ValueError("announcement after cutoff")
    for field in ("cash_per_share", "cash_usd_per_share", "shares_per_share"):
        amount = attrs.get(field)
        if amount is not None and (type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0):
            raise ValueError(f"invalid {field}")
    if attrs.get("cash_usd_per_share") is not None:
        if attrs.get("currency") != "USD" or attrs.get("cash_per_share") is not None:
            raise ValueError("use one cash amount and its currency")
    currency = attrs.get("currency")
    if attrs.get("cash_per_share") is not None and not (isinstance(currency, str) and currency.strip()):
        raise ValueError("give the currency")
    ended = status != "proposed"
    if attrs.get("retired", ended) != ended:
        raise ValueError("only closing or termination retires a proposal")
    if prior and not prior.get("retired") and announced != prior.get("announced"):
        raise ValueError("resolve the standing proposal before replacing its announcement")
    if not ended:
        if "resolved" in attrs:
            raise ValueError("a pending deal has no resolution date")
    else:
        if not prior or prior.get("retired"):
            raise ValueError("no matching proposal to resolve")
        resolved = _day(attrs.get("resolved"), "resolved")
        if not announced <= resolved <= store.as_of:
            raise ValueError("resolution outside the proposal to cutoff interval")
        original = {old["source_id"] for old in prior.get("citations", ())}
        sources = {store.resolve_id(item["source_id"]) for item in citations}
        if not any(store.read(identity).attributes.get("published", "")[:10] >= resolved
                   for identity in sources - original):
            raise ValueError("cite the closing or termination on or after the resolution date")
    return {"retired": ended}


def record_disclosure(store, feature, subject_id, *, author_id, text, changes, citations=(), unknown=False):
    """Apply explicit member changes and their count atomically. An omitted member stays unchanged."""
    if not store.as_of or feature not in KINDS:
        raise ValueError("use a dated store and a disclosure definition")
    subject_id = store.resolve_id(subject_id)
    if store.read(subject_id).kind != "Entity":
        raise ValueError("expected a subject Entity")
    definition = store.read_feature(feature)
    if definition.type != "count":
        raise ValueError("a disclosure needs a count definition")
    previous = _latest(store, definition.id, subject_id)
    existing = {item["key"]: item for item in members(store, feature, subject_id, ended=True)}
    standing = {key for key, item in existing.items() if not item.get("retired")}
    changes = list(changes)
    if unknown and (changes or standing or previous and previous.attributes["value"] is not None):
        raise ValueError("silence cannot erase a prior reading")
    records, links, changed = [], [], set()
    evidence = list(citations)
    kind = KINDS[feature]
    for index, change in enumerate(changes):
        other, label = change.get("other_id"), change.get("label")
        if bool(other) == bool(label) or (label and (not isinstance(label, str) or not label.strip())):
            raise ValueError("give one other_id or a disclosure-specific label")
        other = store.resolve_id(other) if other else None
        key = f"{kind}:{other}" if other else f"{kind}:unresolved:{label}"
        if key in changed:
            raise ValueError(f"duplicate change for {key}")
        changed.add(key)
        prior = existing.get(key)
        attrs = change["attributes"]
        if set(attrs) & {"set", "feature", "key", "kind", "citations", "member", "label"}:
            raise ValueError("the definition and counterparty determine the member key")
        passages = list(change["citations"])
        if not passages:
            raise ValueError("cite each changed member")
        extra = _customer(attrs, other) if kind == "customer" else _target(store, attrs, prior, passages)
        attributes = {"set": definition.id, "kind": kind, "key": key, "value": None} | attrs | extra
        if not other:
            attributes["label"] = label
        if attributes.get("retired"):
            if key not in standing:
                raise ValueError(f"cannot retire absent {key}")
            standing.remove(key)
        else:
            standing.add(key)
        ref = f"member{index}"
        records.append({"ref": ref, "kind": "Variable", "text": change["text"],
                        "attributes": attributes, "citations": passages})
        evidence.extend(passages)
        links.append({"from_id": ref, "to_id": subject_id, "relation": "about"})
        if other:
            links.append({"from_id": ref, "to_id": other, "relation": "with"})
        if prior:
            links.append({"from_id": ref, "to_id": prior["id"], "relation": "updates"})
    if not evidence and not unknown:
        raise ValueError("cite the reading, including explicit absence")
    head = {"feature": definition.id, "key": feature, "value": None if unknown else len(standing)}
    records.append({"ref": "head", "kind": "Variable", "text": text, "attributes": head, "citations": evidence})
    links.append({"from_id": "head", "to_id": subject_id, "relation": "about"})
    if previous:
        links.append({"from_id": "head", "to_id": previous.id, "relation": "updates"})
    return store.contribute(author_id=author_id, records=records, links=links)
