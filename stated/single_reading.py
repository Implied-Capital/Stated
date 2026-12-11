"""A single reading: one request, with no tools, in place of a session, for a feature run over many subjects.

A session reads across a subject's documents with the `stated` commands and writes its own value. A single
reading is given one excerpt, the passages of the subject's newest counted document nearest the feature's
question, and answers in JSON with a quote for every value. Stated then does the writing: each quote is
resolved against the stored text as any citation is, and an answer with a quote that is not there writes
nothing. It is a way to run an agentic feature, chosen for a run and not kept on the definition, for a field
read once a year for a thousand companies. See docs/map.md.
"""

import json
import re

from .feature_runs import _is_set
from .features import _latest, fits
from .relationships import TOLERANCE, members

PASSAGES = 30  # Passages of up to 2,000 characters given to one reading.


def newest_document(db, subject_id: str, forms=(), items=()):
    """The newest Source about the subject that the cutoff sees and the run counts, or None."""
    for record in db.sources_about(subject_id, limit=100).records:
        attributes = record.attributes
        if not (forms or items) or attributes.get("form") in forms or set(attributes.get("items") or ()) & set(items):
            return record
    return None


def question(definition) -> str:
    """What the excerpt is searched for: the first paragraph of the instructions."""
    return " ".join(definition.instructions.strip().split("\n\n")[0].split())[:1000]


def excerpt(db, source_id: str, query: str, limit: int = PASSAGES) -> list[tuple[int, int, str]]:
    """The passages of one document nearest a question, in the document's order, each (start, end, text): all
    of them when it has no more than `limit`. A document held here is searched here; one a catalog names is
    searched by the service."""
    held, elsewhere = db.text_held([source_id])
    if held and db.count_passages(held)[0] <= limit:
        text = db.read_source_text(held[0]).encode("utf-8")
        passages = [(p.start_byte, p.end_byte, text[p.start_byte:p.end_byte].decode("utf-8"))
                    for p in db.read_passages(held[0], limit=limit)]
    elif held:
        from .embedding import embedder_from_environment
        from .retrieval import candidates
        found, _ = candidates(db, query, source_ids=held, embedder=embedder_from_environment(), limit=limit)
        passages = [(p.start_byte, p.end_byte, p.text) for p in found]
    else:
        from .hosted import search, service_address
        address = service_address()
        if address is None:
            raise ValueError(f"the text of {source_id} is with a service, and reading from one is turned off")
        passages = [p[1:] for p in search(address, query, as_of=db.as_of, filings=tuple(elsewhere), limit=limit)[0]]
    return sorted(set(passages))


def prompt(definition, subject: str, day: str, document, passages) -> str:
    from .feature_runs import _value_type
    if _is_set(definition):
        shape = ('{"members": [{"member": "<one of the list>", "value": 0.0, "quote": "<a passage copied from the '
                 'excerpt, word for word, under 200 characters>"}]}\nGive every member that applies, and '
                 '{"members": []} if the excerpt does not let you tell.')
        listed = f"\nThe list a member is taken from: {', '.join(definition.categories)}."
    else:
        shape = ('{"value": <a value of the type, or null>, "quote": "<a passage copied from the excerpt, word for '
                 'word, under 200 characters, that the value rests on; null with a null value>"}')
        listed = ""
    body = "\n\n".join(f"[bytes {start}-{end}]\n{text.strip()}" for start, end, text in passages)
    return (f"You are given an excerpt of one document about {subject} and a question to answer from it, as of "
            f"{day}. Describe what the excerpt says. Do not forecast, and use nothing you know about the subject "
            "from elsewhere or from later. Run no command and read nothing else.\n\n"
            f"### {definition.key}\nValue type: {_value_type(definition)}.{listed}\nInstructions:\n"
            f"{definition.instructions.strip()}\n\n### The document\n{' '.join(document.text.split())}, published "
            f"{document.attributes.get('published', 'on an unknown date')}. Excerpt, in the document's order:\n\n"
            f"{body}\n\n### Answer\nJSON only, no other text:\n{shape}")


def parse(definition, answer: str) -> dict:
    """The answer as {"members": {member: (value, quote)}} for a set or {"value", "quote"}; ValueError if it is
    not the shape asked for or a value does not fit the definition."""
    found = re.search(r"\{.*\}", answer, flags=re.S)
    try:
        raw = json.loads(found.group(0)) if found else None
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        raise ValueError("the answer is not a JSON object")
    quoted = lambda q: isinstance(q, str) and len(q.strip()) >= 12
    if not _is_set(definition):
        value, quote = raw.get("value"), raw.get("quote")
        if isinstance(value, list) or not fits(definition, value) or (value is not None and not quoted(quote)):
            raise ValueError(f"{value!r} with the quote {quote!r} is not a value of {definition.key} and its passage")
        return {"value": value, "quote": quote if value is not None else None}
    out = {}
    for item in raw.get("members") if isinstance(raw.get("members"), list) else [None]:
        if not isinstance(item, dict) or item.get("member") not in definition.categories or item["member"] in out \
                or item.get("value") is None or isinstance(item["value"], list) or not fits(definition, item["value"]) \
                or not quoted(item.get("quote")):
            raise ValueError(f"{item!r} is not a member of {definition.key} with its value and passage")
        out[item["member"]] = (item["value"], item["quote"].strip())
    return {"members": out}


def write(db, definition, subject_id: str, source_id: str, answer: dict, author: str) -> str:
    """Write what a reading found, at the store's cutoff, or confirm the latest value when it found the same.
    Every quote is resolved against the document's stored text; one that is not there refuses the whole write."""
    latest = _latest(db, definition.id, subject_id)
    cite = lambda quote: [{"source_id": source_id, "quote": quote}]
    about = lambda ref: {"from_id": ref, "to_id": subject_id, "relation": "about"}
    units = {"units": definition.units} if definition.units else {}
    records, links = [], []
    if _is_set(definition):
        standing = {m["member"]: m for m in members(db, definition.id, subject_id)}
        read = answer["members"]
        for index, name in enumerate(sorted(read.keys() | standing.keys())):
            value, quote = read.get(name, (None, None))
            before = standing.get(name)
            if before is not None and value is not None and abs(value - (before.get("value") or 0)) <= TOLERANCE:
                read[name] = (before.get("value"), quote)  # It stands as it is.
                continue
            ref = f"m{index}"
            attributes = {"set": definition.id, "kind": definition.key, "key": f"{definition.key}:{name}",
                          "member": name, "value": value} | units | ({"retired": True} if value is None else {})
            records.append({"ref": ref, "kind": "Variable", "attributes": attributes,
                            "text": f"{name}: {value}, read from one excerpt." if value is not None
                            else f"{name} is no longer in the latest report's mix."}
                           | ({"citations": cite(quote)} if quote else {}))
            links.append(about(ref))
            if before is not None:
                links.append({"from_id": ref, "to_id": before["id"], "relation": "updates"})
        value = round(sum(v for v, _ in read.values() if v is not None), 6) if read else None
    else:
        value = answer["value"]
    same = latest is not None and not records and (
        latest.attributes.get("value") == value or (isinstance(value, (int, float)) and not isinstance(value, bool)
        and isinstance(latest.attributes.get("value"), (int, float)) and abs(latest.attributes["value"] - value) <= 1e-9))
    if same and latest.as_of < db._stamp():
        db.confirm_value(latest.id, author_id=author)
        return f"{definition.key}: confirmed {latest.id}, the reading is unchanged."
    if same:
        return f"{definition.key}: {latest.id} already stands for this date."
    quote = None if _is_set(definition) else answer["quote"]
    records.append({"ref": "head", "kind": "Variable", "text": f"A single reading of {source_id}.",
                    "attributes": {"feature": definition.id, "key": definition.key, "value": value} | units}
                   | ({"citations": cite(quote)} if quote else {}))
    links.append(about("head"))
    if latest is not None:
        links.append({"from_id": "head", "to_id": latest.id, "relation": "updates"})
    made = db.contribute(author_id=author, records=records, links=links)
    return f"{definition.key}: {made.records['head'].id}, value {json.dumps(value)}, {len(records) - 1} members written."
