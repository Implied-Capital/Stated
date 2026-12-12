"""Read a company's standing relationships and their filing excerpts at one cutoff."""

from dataclasses import asdict
import json

from ..features import _day, _latest
from ..store import RecordStore


def _companies(store, query):
    """Use the latest visible filing with ticker labels per company. Never join companies on a ticker."""
    query = query.strip()
    if not query:
        return []
    cik = query.zfill(10) if query.isdecimal() else None
    ticker = query.upper() if not cik and len(query) <= 10 else None
    matches = {}
    for identity, text, code in store._db.execute(
            f"""SELECT e.id, e.text, json_extract(e.attributes, '$.cik') FROM records e
                WHERE e.kind = 'Entity' AND {store._seen('e')}
                  AND (instr(lower(e.text), lower(?)) OR json_extract(e.attributes, '$.cik') = ?
                       OR (json_type(e.attributes, '$.aliases') = 'array' AND EXISTS (
                           SELECT 1 FROM json_each(e.attributes, '$.aliases') alias
                           WHERE alias.type = 'text' AND instr(lower(alias.value), lower(?)))))
                ORDER BY e.text, e.id LIMIT 51""", (query, cik, query)):
        matches[identity] = {"id": identity, "name": text, "cik": code}
    if ticker:
        candidates = store._db.execute(
            f"""SELECT DISTINCT e.id, e.text, e.record_key, json_extract(e.attributes, '$.cik')
                FROM records f CROSS JOIN links a ON a.from_key = f.record_key AND a.relation = 'about'
                CROSS JOIN records e ON e.record_key = a.to_key AND e.kind = 'Entity'
                WHERE f.kind = 'Source' AND instr(upper(f.attributes), ?) AND {store._seen('a', link=True)}""",
            (json.dumps(ticker),))
        for identity, name, key, code in candidates:
            latest = store._db.execute(
                f"""SELECT json_extract(f.attributes, '$.tickers'), json_extract(f.attributes, '$.published')
                    FROM links a JOIN records f ON a.from_key = f.record_key
                    WHERE a.to_key = ? AND a.relation = 'about' AND f.kind = 'Source'
                      AND json_type(f.attributes, '$.tickers') = 'array' AND {store._seen('a', link=True)}
                    ORDER BY json_extract(f.attributes, '$.published') DESC, f.record_key DESC LIMIT 1""", (key,)).fetchone()
            if latest and ticker in [str(label).upper() for label in json.loads(latest[0])]:
                matches[identity] = {"id": identity, "name": name, "cik": code, "ticker": ticker, "filed": latest[1]}
    return sorted(matches.values(), key=lambda item: ("ticker" not in item, item["name"], item["id"]))


def _evidence(store, citation):
    identity = citation.get("source_id")
    try:
        source = store.read(identity)
    except KeyError:
        return {"unavailable": True}
    attrs = source.attributes
    local = store._db.execute("SELECT 1 FROM source_content WHERE source_key = ?", (store._record_key(identity),)).fetchone()
    quote = citation.get("quote")
    if local and citation.get("start_byte") is not None and citation.get("end_byte") is not None:
        try:
            passage = store.read_source_text(identity, start_byte=citation["start_byte"], end_byte=citation["end_byte"])
        except ValueError:
            return {"unavailable": True}
        if quote is not None and passage != quote:
            return {"unavailable": True}
        quote = passage
    return {"source": identity, "quote": quote, "title": source.text, "local": bool(local),
            "form": attrs.get("form"), "published": attrs.get("published"), "url": attrs.get("url")}


def _excerpts(store, identity):
    """Short, titled, local passages filed about this company, independent of any feature."""
    rows = store._db.execute(
        f"""SELECT f.id, f.attributes, c.text_utf8
            FROM links a JOIN records f ON a.from_key = f.record_key
            JOIN source_content c ON c.source_key = f.record_key
            WHERE a.relation = 'about' AND a.to_key = ? AND f.kind = 'Source'
              AND json_type(f.attributes, '$.excerpt_title') = 'text'
              AND length(c.text_utf8) <= 4096 AND {store._seen('a', link=True)}
            ORDER BY json_extract(f.attributes, '$.published') DESC, f.id LIMIT 20""",
        (store._record_key(identity),))
    excerpts = []
    for source, encoded, passage in rows:
        attrs = json.loads(encoded)
        excerpts.append({"source": source, "title": attrs["excerpt_title"], "quote": passage.decode(),
                         "published": attrs.get("published"), "form": attrs.get("form"),
                         "url": attrs.get("url"), "local": True})
    return excerpts


def _disclosure(store, relationship):
    """Select display fields from the standing version, including on reverse traversal."""
    fields = {
        "acquisition_target": ("status", "announced", "cash_per_share", "cash_usd_per_share",
                               "currency", "shares_per_share"),
        "customer": ("named", "label", "period", "channels"),
    }.get(relationship.kind)
    if fields is None:
        return {}
    attrs = store.read(relationship.id).attributes
    return {field: attrs[field] for field in fields if field in attrs}


def browse(path, date, query="", identity=""):
    with RecordStore(path, as_of=_day(date, "date"), read_only=True) as store:
        attached = any(layer.name == "map" and not layer.writable for layer in store.layers())
        result = {"date": date, "attached": attached}
        if not identity:
            found = _companies(store, query)
            return result | {"matches": found[:50], "more": len(found) > 50}
        entity = store.read(identity)
        rows = store.relationships(entity.id, limit=201)
        items = []
        for relationship in rows[:200]:
            item = asdict(relationship)
            item["feature"] = store.read_feature(relationship.set).key
            item["disclosure"] = _disclosure(store, relationship)
            item["citations"] = [_evidence(store, citation) for citation in relationship.citations]
            items.append(item)
        coverage = []
        for definition in store.list_features():
            if (definition.type == "count" or (definition.type == "number" and definition.categories)) and not definition.formula:
                head = _latest(store, definition.id, identity)
                if head:
                    coverage.append({"feature": definition.key, "date": head.as_of, "value": head.attributes["value"],
                                     "units": definition.units})
        return result | {"id": entity.id, "name": entity.text, "cik": entity.attributes.get("cik"),
                         "relationships": items, "coverage": coverage, "more": len(rows) > 200,
                         "excerpts": _excerpts(store, entity.id)}
