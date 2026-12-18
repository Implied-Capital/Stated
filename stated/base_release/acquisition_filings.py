"""Dated readings of acquisition filings, including reports from the target's side."""

from collections import defaultdict
from copy import copy
from datetime import datetime
from itertools import groupby
from zoneinfo import ZoneInfo
import math
import re

from ..features import _latest

KEY = "acquisition_filings"
FORMS = {"425", "DEFA14A", "SC TO-C", "SC14D9C", "SC TO-T", "SC 14D9",
         "PREM14A", "DEFM14A", "PREM14C", "DEFM14C", "SC 13E3"}
EVENTS = ("agreement", "offer", "change", "ended", "completed", "none")
INSTRUCTIONS = (
    "Classify the reporting company's selected 8-K passages on the day all inputs became public. "
    "Record the parties, the filer's role, any terms per target share and expected closing period. "
    "Distinguish a signed agreement from an offer, a change of terms, termination and completion. "
    "None means no acquisition event identified in those passages. Multiple means different events "
    "read on one date. These observations do not establish current pending status."
)
NUMBERS = ("cash_per_share", "exchange_ratio", "stock_value_per_share")
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10, "one-half": .5, "one-quarter": .25, "one-third": 1 / 3}


def _span(text, quote):
    """Resolve differences in Markdown and spacing to the original characters, never store a rewrite."""
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)
    needle = re.sub(r"[\W_]", "", quote.lower())
    if len(needle) < 12:
        return None
    positions = [i for i, char in enumerate(text) for c in char.lower() if c.isalnum()]
    i = re.sub(r"[\W_]", "", text.lower()).find(needle)
    if i >= 0:
        a, b = positions[i], positions[i + len(needle) - 1] + 1
        while a and text[a - 1] in "$£€":
            a -= 1
        while b < len(text) and text[b] in ".,%":
            b += 1
        return a, b


def _locate(docs, quote):
    for identity, text in docs.items():
        span = _span(text, quote)
        if span:
            a, b = span
            return identity, a, b
    raise ValueError("acquisition quote missing from the supplied filings")


def _context(text, event):
    """Anchor the report itself when the reader did not quote per-share terms."""
    pattern = {"ended": r"terminat|withdraw|abandon|expir",
               "completed": r"consummat|complet|closing of",
               "change": r"amend|revis|increas"}.get(event, r"merger|tender offer|acquir")
    match = re.search(pattern, text, re.I) or re.search(r"Item +\d\.\d\d", text, re.I)
    a = max(0, match.start() - 160) if match else 0
    if not text[a:a + 520].strip():
        a = len(text) - len(text.lstrip())
    return a, min(len(text), a + 520)


def _terms(row, quote):
    numbers = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", quote)]
    numbers.extend(n for word, n in WORDS.items() if re.search(rf"\b{word}\b", quote, re.I))
    for field in NUMBERS:
        value = row.get(field)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0
                                  or not any(abs(n - value) < 5e-5 * max(value, 1) for n in numbers)):
            raise ValueError(f"{field} missing from the cited terms")


def available(row, latest_report):
    """An announcement selected by a later SEC filing cannot be used before that filing."""
    if "trigger" not in row:
        return latest_report
    trigger = row["trigger"]
    if (not isinstance(trigger, dict) or set(trigger) != {"form", "accession", "published"}
            or trigger["form"] not in FORMS or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", trigger["accession"])
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", trigger["published"])):
        raise ValueError("invalid announcement trigger")
    day = datetime.fromisoformat(trigger["published"]).astimezone(ZoneInfo("America/New_York"))
    if row["key"] != f"{row['cik']}_{day:%Y%m%d}":
        raise ValueError("wrong announcement day")
    return max(latest_report, trigger["published"])


def _reading(store, row):
    cik, event, role = row["cik"], row["event"], row["role"]
    if event not in EVENTS or role not in ("target", "acquirer", "none") or type(row["choice"]) is not bool:
        raise ValueError("invalid acquisition event, role or choice")
    if not re.fullmatch(r"[a-zA-Z0-9._/-]{1,64}", row["reader"]):
        raise ValueError("invalid reader")
    if not re.fullmatch(r"[0-9]{10}_[0-9]{8}f?", row["key"]) or row["key"][:10] != cik:
        raise ValueError("invalid acquisition filing key")
    sources = [store.read(identity) for identity in dict.fromkeys(row["documents"])]
    if not sources:
        raise ValueError("missing acquisition sources")
    for source in sources:
        attrs = source.attributes
        if (source.kind != "Source" or source.layer != "base" or attrs.get("form") != "8-K"
                or cik not in [attrs["cik"], *attrs.get("other_ciks", [])]):
            raise ValueError("expected the reporting company's own 8-K or exhibit")
    sources.sort(key=lambda source: source.attributes["published"])
    first, last = (s.attributes["published"] for s in (sources[0], sources[-1]))
    if first != row["first_published"] or not last.endswith("Z"):
        raise ValueError("wrong acquisition publication time")
    accepted = available(row, last)
    day = datetime.fromisoformat(accepted).date().isoformat()
    dated = copy(store)
    dated.as_of = day
    docs = {s.id: dated.read_source_text(s.id) for s in sources}
    sources = [s for s in sources if docs[s.id].strip()]
    if not sources or sources[-1].attributes["published"] != last:
        raise ValueError(f"empty final filing for {row['key']}")
    spans = []
    terms = ""
    for field in ("quote_terms", "quote_close", "quote_event"):
        if row.get(field):
            identity, a, b = _locate(docs, row[field])
            spans.append((identity, a, b))
            if field == "quote_terms":
                terms = docs[identity][a:b]
    _terms(row, terms)
    if not terms and not row.get("quote_event"):
        primary = next((s for s in sources if s.attributes.get("document") == "8-K"), sources[0])
        spans.append((primary.id, *_context(docs[primary.id], event)))
    # A multi-report reading must also cite the last document used, even when the
    # terms were in an earlier report. This controls feature-table availability.
    if not any(store.read(sid).attributes["published"] == last for sid, _, _ in spans):
        latest = next(s for s in sources if s.attributes["published"] == last)
        spans.append((latest.id, *_context(docs[latest.id], event)))
    citations = [{"source_id": sid, "start_byte": len(docs[sid][:a].encode()), "end_byte": len(docs[sid][:b].encode())}
                 for sid, a, b in dict.fromkeys(spans)]
    data = {k: row[k] for k in ("key", "event", "role", "cik", "reader", "first_published")}
    data.update(accepted=accepted, documents=list(docs))
    if "trigger" in row:
        data["trigger"] = row["trigger"]
    if event != "none":
        for k in ("acquirer", "target", "other", "expected_close", "close_by"):
            value = row.get(k)
            if value is not None and (not isinstance(value, str) or len(value) > 500):
                raise ValueError(f"invalid {k}")
            data[k] = value
        data.update({k: row.get(k) for k in (*NUMBERS, "choice")})
    return day, data, citations


def _summary(item):
    if item["event"] == "none":
        return "No acquisition event identified in the selected passages."
    return (f"{item['event'].capitalize()} · {item['acquirer'] or 'Unknown buyer'} / "
            f"{item['target'] or 'Unknown target'} · filer role {item['role']}")


def write(store, rows):
    """Stage a batch in a disposable publisher catalog. One feature value per filer per UTC day."""
    by_filer = defaultdict(list)
    seen = set()
    for row in rows:
        if row["key"] in seen:
            raise ValueError(f"duplicate acquisition reading {row['key']}")
        seen.add(row["key"])
        by_filer[row["cik"]].append(_reading(store, row))
    definition = next((f for f in store.list_features() if f.key == KEY), None)
    if not definition:
        definition = store.define_feature(author_id="stated", key=KEY, type="category",
                                          categories=[*EVENTS, "multiple"], instructions=INSTRUCTIONS)
    if definition.instructions != INSTRUCTIONS:
        raise ValueError("unexpected acquisition feature definition")
    companies = defaultdict(list)
    for identity, cik in store._db.execute("""SELECT id, json_extract(attributes,'$.cik') FROM records
            JOIN layers USING(layer_key) WHERE kind='Entity' AND name='base' AND NOT writable"""):
        companies[cik].append(identity)
    for cik, items in by_filer.items():
        if len(companies[cik]) != 1:
            raise ValueError(f"no unique base company for {cik}")
        subject, = companies[cik]
        previous = _latest(store, definition.id, subject)
        items.sort(key=lambda x: (x[0], x[1]["accepted"], x[1]["key"]))
        for day, group in groupby(items, key=lambda x: x[0]):
            if previous and previous.as_of >= day:
                raise ValueError(f"acquisition backfill or duplicate for {cik} on {day}")
            dated = copy(store)
            dated.as_of = day
            events, citations = [], []
            for _, data, spans in group:
                data["evidence"] = list(range(len(citations), len(citations) + len(spans)))
                citations.extend(spans)
                events.append(data)
            kinds = {e["event"] for e in events}
            value = kinds.pop() if len(kinds) == 1 else "multiple"
            record = {"ref": "reading", "kind": "Variable", "text": "\n".join(map(_summary, events)),
                      "attributes": {"feature": definition.id, "key": KEY, "value": value, "events": events},
                      "citations": citations}
            links = [{"from_id": "reading", "to_id": subject, "relation": "about"}]
            if previous:
                links.append({"from_id": "reading", "to_id": previous.id, "relation": "updates"})
            result = dated.contribute(author_id="stated-acquisitions", records=[record], links=links)
            previous = result.records["reading"]


def build(catalog, rows, destination, *, version):
    """Build and apply a checked addition to a disposable, clean publisher catalog."""
    from contextlib import closing
    from pathlib import Path
    import sqlite3
    from tempfile import TemporaryDirectory
    from ..catalog.publishing import _pack
    from ..catalog.layers import _seal, _snapshot, apply_changes
    from ..storage.store import RecordStore

    if not rows:
        return None
    folder = Path(destination)
    (folder / "changes").mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp, RecordStore(catalog) as source:
        layers = source.layers()
        if (len(layers) != 2 or not layers[0].writable or layers[1].name != "base" or layers[1].version != version
                or any(source._db.execute(f"SELECT 1 FROM {table} JOIN layers USING(layer_key) WHERE writable LIMIT 1").fetchone()
                       for table in ("records", "links"))):
            raise ValueError("use a clean publisher catalog for the specified version")
        path = Path(tmp) / "staging.sqlite"
        with closing(sqlite3.connect(path)) as target:
            source._db.backup(target)
        with RecordStore(path) as store:
            write(store, rows)
            key, = store._db.execute("SELECT layer_key FROM layers WHERE writable").fetchone()
            snapshot = _snapshot(store._db, key, exporting=True, base_layer="base", carry_updates=True)
            through = max(r["as_of"] for r in snapshot.records)
            if through > version.replace(".", "-"):
                raise ValueError("filings after the base version")
        anchor = snapshot.records[-1]["id"]
        change = Path(tmp) / "addition.sqlite"
        _seal(snapshot, "base", version, change)
        result = apply_changes(source, change, follows=version, anchor=anchor)
        file, digest = _pack(change, folder, "changes/base")
        return {"version": version, "feature": KEY, "file": file, "sha256": digest, "anchor": anchor,
                "through": through, "readings": len(rows), "issuers": len({r["cik"] for r in rows}),
                "records_added": result.records["added"], "links_added": result.links["added"]}
