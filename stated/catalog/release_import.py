"""Systematically load checked rows from published feature files into the research graph."""

from copy import copy
import json
from uuid import NAMESPACE_URL, uuid5

from .layers import _install_definitions
from .releases import _instant, read_release


AUTHOR = "stated-published"


def _definition(item):
    return item | {"minimum": item["min"], "maximum": item["max"], "author_id": AUTHOR,
                   "categories": json.dumps(item["categories"]) if item["categories"] is not None else None,
                   "formula": None, "replaces": None, "every": None, "starts": None}


def _passages(row):
    for index, entry in enumerate(row["evidence"]):
        yield None, index, entry
    for line in row.get("members", []):
        for index, entry in enumerate(line["evidence"]):
            yield line["member"], index, entry


def _issuer(row):
    return {field: row[field] for field in ("cik", "company", "tickers") if field in row}


def _bind(db, release):
    """Resolve issuers independently of filings. Some releases cite a predecessor's filing."""
    issuers = {row["cik"] for row in release.rows}
    urls = {entry["source"] for row in release.rows for _, _, entry in _passages(row)}
    subjects, sources, problems = {}, {}, set()
    for kind, field, wanted, matches in (("Entity", "cik", issuers, subjects), ("Source", "url", urls, sources)):
        for identity, attributes in db.execute(
                f"""SELECT r.id, r.attributes FROM records r JOIN layers l USING (layer_key)
                    WHERE l.name = 'base' AND NOT l.writable AND r.kind = ?
                      AND json_extract(r.attributes, '$.{field}') IN (SELECT value FROM json_each(?))""",
                (kind, json.dumps(sorted(wanted)))):
            attrs = json.loads(attributes)
            name = attrs[field]
            if name in matches:
                problems.add(f"ambiguous {kind} {name}")
            matches[name] = (identity, attrs)
    for cik in issuers - subjects.keys():
        problems.add(f"missing issuer CIK {cik}")
    other_issuers = set()
    for row in release.rows:
        for _, _, entry in _passages(row):
            url = entry["source"]
            if url not in sources:
                problems.add(f"missing filing {entry['accession']} {url}")
                continue
            identity, attrs = sources[url]
            if (any(attrs.get(field) != entry[field] for field in ("accession", "document", "form"))
                    or _instant(attrs["published"]) != _instant(entry["accepted"])
                    or not url.endswith("/" + entry["path"].removesuffix(".md"))):
                problems.add(f"filing metadata mismatch for {entry['accession']} {url}")
            if attrs.get("cik") != row["cik"]:
                other_issuers.add((row["cik"], entry["accession"]))
    if problems:
        raise ValueError(f"{len(problems)} unresolved identities: " + "; ".join(sorted(problems)[:10]))
    return subjects, sources, sorted(other_issuers)


def _citations(store, sources, entries):
    citations = []
    for entry in entries:
        source = sources[entry["source"]][0]
        start, end = entry["start_byte"], entry["end_byte"]
        if start is None:
            citation = store._resolve_citation({"source_id": source, "quote": entry["quote"]})
        else:
            quote = store.read_source_text(source, start_byte=start, end_byte=end)
            if quote != entry["quote"]:
                raise ValueError(f"quote mismatch in {entry['accession']} at byte {start}")
            citation = {"source_id": source, "quote": quote, "start_byte": start, "end_byte": end}
        citations.append(citation)
    return citations


def _selected(release, sources, scope):
    for row in release.rows:
        for member, index, entry in _passages(row):
            source, attrs = sources[entry["source"]]
            if scope == "all" or entry["start_byte"] is None or attrs.get("cik") != row["cik"]:
                yield row, member, index, entry, source


def check_release(store, directory, *, scope, cik=None):
    """Check every selected passage at its reading date, collecting errors without loading values."""
    if store.as_of or scope not in ("exceptions", "all"):
        raise ValueError("check a release without a cutoff and choose scope 'exceptions' or 'all'")
    release = read_release(directory, cik=cik)
    subjects, sources, others = _bind(store._db, release)
    dated = copy(store)
    checked, missing_offsets = 0, 0
    failures, filings = [], set()
    review = {}
    for row, member, index, entry, source in _selected(release, sources, scope):
        dated.as_of = row["date"]
        checked += 1
        missing_offsets += entry["start_byte"] is None
        filings.add(source)
        filing = sources[entry["source"]][1]
        if filing.get("cik") != row["cik"]:
            key = row["cik"], row["date"], source
            if key not in review:
                subject = subjects[row["cik"]][0]
                review[key] = {"published_issuer": _issuer(row), "date": row["date"],
                               "entity_id": subject, "entity": store.read(subject).text,
                               "source_id": source, "filing_cik": filing.get("cik"),
                               "accession": entry["accession"], "document": entry["document"],
                               "url": entry["source"], "passages": 0}
            review[key]["passages"] += 1
        try:
            _citations(dated, sources, [entry])
        except (ValueError, KeyError) as error:
            failures.append({"cik": row["cik"], "date": row["date"], "member": member, "index": index,
                             "source_id": source, "accession": entry["accession"], "error": str(error)})
    summary = release.summary()
    return summary | {"scope": scope, "checked": checked, "missing_offsets": missing_offsets,
                      "filings_checked": len(filings), "other_issuer_filings": others,
                      "issuer_review": [review[key] for key in sorted(review)],
                      "identity_review_required": bool(review or summary["without_membership"]),
                      "failures": failures, "evidence_ok": not failures}


def _variables(release, row, standing):
    """Produce changes to members before the head whose total the graph will check."""
    key = release.key
    if key == "business_mix":
        current = {line["member"]: line for line in row["members"]}
        for name in sorted(standing | current.keys()):
            line = current.get(name)
            if line and line["since"] < row["date"]:
                continue
            attributes = {"set": row["definition"], "key": f"{key}:{name}", "kind": key, "member": name,
                          "units": release.definitions[key]["units"], "value": line["value"] if line else None}
            if not line:
                attributes["retired"] = True
            yield attributes, line["evidence"] if line else row["evidence"]
        standing.clear()
        standing.update(current)
    for name, definition in release.definitions.items():
        attributes = {"key": name, "feature": definition["id"],
                      "value": row["value"] if name == key else row["basis"]}
        if definition["units"]:
            attributes["units"] = definition["units"]
        if "basis" in row:
            attributes["basis"] = row["basis"]
        yield attributes, row["evidence"]


def _prepare(store, release, subjects, sources):
    standing = {}
    for row in release.rows:
        store.as_of = row["date"]
        cik = row["cik"]
        for attributes, entries in _variables(release, row, standing.setdefault(cik, set())):
            try:
                citations = _citations(store, sources, entries)
            except (ValueError, KeyError) as error:
                raise ValueError(f"{cik} on {row['date']}: {error}") from None
            attributes.update(published_issuer=_issuer(row), published_written=row["written"],
                              model=release.model, citations=citations)
            if row["period"] is not None:
                attributes["period"] = row["period"]
            if "feature" in attributes:
                attributes["available"] = row["available"]
            identity = f"https://data.statedlabs.com/features/{row['definition']}/{cik}/{row['date']}/{attributes['key']}"
            yield str(uuid5(NAMESPACE_URL, identity)), subjects[cik][0], row["date"], row["text"], attributes


def _same(held, attributes):
    """Company JSON has subsecond precision; bulk Parquet records the same write to the second."""
    if held == attributes:
        return True
    if "published_written" not in held:
        return False
    first, second = (_instant(item["published_written"]) for item in (held, attributes))
    return (not (first.microsecond and second.microsecond)
            and first.replace(microsecond=0) == second.replace(microsecond=0)
            and held == attributes | {"published_written": held["published_written"]})


def _write(store, prepared):
    previous, added = {}, 0
    for identity, subject, day, text, attributes in prepared:
        store.as_of = day
        series = subject, attributes["key"]
        before = previous.get(series)
        previous[series] = identity
        held = store._db.execute("SELECT kind, text, attributes, as_of FROM records WHERE id = ?", (identity,)).fetchone()
        if held:
            if (held["kind"] != "Variable" or held["text"] != text or held["as_of"] != day
                    or not _same(json.loads(held["attributes"]), attributes)):
                raise ValueError(f"conflicting published value for {series} on {day}")
            continue
        store._insert_record("Variable", text, store._encode(attributes), AUTHOR, identity)
        links = [("supported_by", source) for source in dict.fromkeys(c["source_id"] for c in attributes["citations"])]
        if before:
            links.append(("updates", before))
        links.append(("about", subject))
        for relation, target in links:
            link_id = str(uuid5(NAMESPACE_URL, f"{identity}/{relation}/{target}"))
            link = store._insert_link(identity, target, relation, "", AUTHOR, link_id=link_id)
            store._refuse_second_value(link)
        added += 1
    return added


def import_release(store, directory, *, cik=None, dry_run=False):
    """Check all identities and evidence before taking a write lock. Import the release atomically."""
    if store.as_of or store.read_only:
        raise ValueError("load a published release in a writable workspace without a cutoff")
    return _import(store, read_release(directory, cik=cik), dry_run=dry_run)


def _import(store, release, *, dry_run=False):
    layers = store.layers()
    subjects, sources, others = _bind(store._db, release)
    summary = release.summary() | {"filings": len(sources), "other_issuer_filings": others,
                                   "text_bytes": sum(store.source_fingerprint(source)[1] for source, attrs in sources.values())}
    if dry_run:
        exceptions = {source for *_, source in _selected(release, sources, "exceptions")}
        return summary | {"exception_filings": len(exceptions),
                          "exception_text_bytes": sum(store.source_fingerprint(source)[1] for source in exceptions)}
    dated = copy(store)
    prepared = list(_prepare(dated, release, subjects, sources))
    with store._db:
        store._db.execute("BEGIN IMMEDIATE")
        if store.layers() != layers:
            raise ValueError("the installed layers changed while checking the release; retry the import")
        _install_definitions(store._db, [_definition(item) for item in release.definitions.values()])
        added = _write(dated, prepared)
    return summary | {"added": added, "unchanged": len(prepared) - added}
