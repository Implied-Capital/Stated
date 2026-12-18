"""Answer documents: what a session returns for a question, checked against the graph and its documents
before it is shown. Checking only reads, so a read-only session can run it.

An answer is a JSON object with a one-line `title`, a `body`, numbered `sources` and optional `blocks`
(text, quote, chart, flow). `[n]` in body or text cites `sources[n - 1]`. A source names a record: a
document, with a quote from its stored text, or a record a run wrote. Every figure a chart draws names
where it comes from: a Variable supplies its stored value, a document a quoted passage that holds the
figure as written, and any other record must contain the figure as written, so a chart cannot show a
number that is not held. Opened at a cutoff, the store hides what that date could not see, and an answer
that cites it does not pass.
"""

from dataclasses import dataclass
import re

MAX_BLOCKS = 6
RETIRED_STATUSES = ("superseded", "retracted")  # No longer the current understanding: not cited.
_KEYS = {
    "answer": ({"title", "body"}, {"sources", "blocks"}),
    "source": ({"record"}, {"quote"}),
    "text": ({"type", "text"}, set()),
    "quote": ({"type", "source"}, set()),
    "chart": ({"type", "unit", "rows"}, {"caption", "whole", "rest_label", "lead"}),
    "flow": ({"type", "from", "parts"}, {"to", "unit", "whole", "rest_label", "caption", "lead"}),
    "node": ({"label"}, {"note", "items"}),
    "row": ({"label", "parts"}, set()),
    "part": ({"label", "record"}, {"value", "as_written", "scale", "period", "note", "quote"}),
}


@dataclass(frozen=True)
class AnswerCheck:
    ok: bool
    problems: tuple[str, ...]
    answer: dict | None  # The document with full record IDs and every figure's value, when ok.


def check_answer(db, answer: object) -> AnswerCheck:
    """Check an answer document against the graph; problems are reported, not raised."""
    problems: list[str] = []
    if not _shape(answer, "answer", "answer", problems):
        return AnswerCheck(False, tuple(problems), None)
    title, body = answer["title"], answer["body"]
    if not _text(title) or "\n" in title or len(title) > 120:
        problems.append("title must be one nonblank line of at most 120 characters")
    if not _text(body):
        problems.append("body must be a nonblank string")
    sources = answer.get("sources", [])
    blocks = answer.get("blocks", [])
    if not isinstance(sources, list) or not isinstance(blocks, list):
        return AnswerCheck(False, tuple(problems + ["sources and blocks must be lists"]), None)
    if len(blocks) > MAX_BLOCKS:
        problems.append(f"an answer has at most {MAX_BLOCKS} blocks")
    resolved_sources = [_source(db, source, f"sources[{i + 1}]", problems) for i, source in enumerate(sources)]
    used: set[int] = set()
    _markers(body, "body", len(sources), used, problems)
    resolved_blocks = []
    for i, block in enumerate(blocks):
        where = f"blocks[{i + 1}]"
        kind = block.get("type") if isinstance(block, dict) else None
        if kind not in _BLOCKS:
            problems.append(f"{where}: type must be text, quote, chart or flow")
        elif _shape(block, kind, where, problems):
            resolved_blocks.append(_BLOCKS[kind](db, block, where, sources, used, problems))
    if any(isinstance(b, dict) and "lead" in b and not isinstance(b["lead"], bool) for b in blocks):
        problems.append("lead must be true or false")
    if sum(isinstance(b, dict) and b.get("lead") is True for b in blocks) > 1:
        problems.append("at most one block may be the lead")
    for unused in sorted(set(range(1, len(sources) + 1)) - used):
        problems.append(f"sources[{unused}] is never cited; cite it with [{unused}] or remove it")
    if problems:
        return AnswerCheck(False, tuple(problems), None)
    return AnswerCheck(True, (), {"title": title, "body": body, "sources": resolved_sources, "blocks": resolved_blocks})


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _shape(value, name, where, problems):
    required, optional = _KEYS[name]
    if not isinstance(value, dict):
        problems.append(f"{where} must be an object")
        return False
    missing, unknown = sorted(required - value.keys()), sorted(value.keys() - required - optional)
    if missing:
        problems.append(f"{where} lacks {', '.join(missing)}")
    if unknown:
        problems.append(f"{where} has unknown keys: {', '.join(unknown)}")
    return not missing and not unknown


def _record(db, value, where, problems):
    try:
        record = db.read(db.resolve_id(value))
    except (KeyError, ValueError, TypeError):
        problems.append(f"{where}: no record {value!r}")
        return None
    if record.attributes.get("status") in RETIRED_STATUSES:
        problems.append(f"{where}: record {record.id[:8]} is {record.attributes['status']}")
        return None
    return record


def _evidence(db, record):
    """The texts a quote or figure may come from: the record's own text and the passages it cites."""
    texts = [record.text]
    for citation in record.attributes.get("citations") or []:
        if not isinstance(citation, dict):
            continue
        quote = citation.get("quote")
        if not isinstance(quote, str):
            try:
                quote = db.read_source_text(citation.get("source_id"), start_byte=citation.get("start_byte"),
                                            end_byte=citation.get("end_byte"))
            except (KeyError, ValueError):
                continue
        texts.append(quote)
    return texts


def _in_document(db, record, quote):
    """Whether the quote is exact text of the document the Source record holds."""
    try:
        return _text(quote) and bool(db.locate_source_text(record.id, quote, limit=1))
    except (KeyError, ValueError):  # No stored text, or none the cutoff sees.
        return False


def _source(db, source, where, problems):
    """A source resolved for the reader: the record's own text, and for a quote, the document it is from."""
    if not _shape(source, "source", where, problems) or (record := _record(db, source["record"], where, problems)) is None:
        return None
    resolved = {"record": record.id, "kind": record.kind, "text": record.text}
    if record.kind == "Source":  # A document is cited by its own words.
        if "quote" not in source:
            problems.append(f"{where}: a document is cited with a quote from its text")
        elif not _in_document(db, record, source["quote"]):
            problems.append(f"{where}: the quote is not in the text of document {record.id[:8]}")
        return resolved | ({"quote": source["quote"]} if "quote" in source else {})
    if "quote" in source:
        quote = source["quote"]
        if not _text(quote) or not any(quote in text for text in _evidence(db, record)):
            problems.append(f"{where}: the quote is not in record {record.id[:8]} or the passages it cites")
            return resolved | {"quote": quote}
        resolved["quote"] = quote
        if (document := _cited_in(db, record, quote)) is not None:
            resolved["cited"] = document
    return resolved


def _cited_in(db, record, quote):
    """The Source whose cited passage holds the quote, as {source, title}; None when it is the record's own words."""
    for citation in record.attributes.get("citations") or []:
        if not isinstance(citation, dict):
            continue
        passage = citation.get("quote")
        if not isinstance(passage, str):
            try:
                passage = db.read_source_text(citation.get("source_id"), start_byte=citation.get("start_byte"),
                                              end_byte=citation.get("end_byte"))
            except (KeyError, ValueError):
                continue
        if quote in passage:
            try:
                document = db.read(citation["source_id"])
            except (KeyError, TypeError):
                return None
            return {"source": document.id, "title": document.text.split(". ")[0][:120]}
    return None


def _markers(text, where, count, used, problems):
    for marker in re.findall(r"\[(\d+)\]", text if isinstance(text, str) else ""):
        if not 1 <= int(marker) <= count:
            problems.append(f"{where} cites [{marker}], which is not among the sources")
        used.add(int(marker))


def _text_block(db, block, where, sources, used, problems):
    if not _text(block["text"]):
        problems.append(f"{where}: text must be a nonblank string")
    _markers(block["text"], where, len(sources), used, problems)
    return dict(block)


def _quote_block(db, block, where, sources, used, problems):
    number = block["source"]
    if type(number) is not int or not 1 <= number <= len(sources):
        problems.append(f"{where}: source must be the number of a source")
    else:
        used.add(number)
        if not isinstance(sources[number - 1], dict) or "quote" not in sources[number - 1]:
            problems.append(f"{where}: sources[{number}] has no quote to show")
    return dict(block)


def _chart_block(db, block, where, sources, used, problems):
    whole = block.get("whole")
    if not _text(block["unit"]) or not isinstance(block["rows"], list) or not block["rows"]:
        problems.append(f"{where}: a chart needs a unit and at least one row")
        return None
    if whole is not None and not _is_number(whole):
        problems.append(f"{where}: whole must be a number")
        whole = None
    rows = []
    for r, row in enumerate(block["rows"]):
        at = f"{where}.rows[{r + 1}]"
        if not _shape(row, "row", at, problems) or not isinstance(row["parts"], list) or not row["parts"]:
            continue
        parts = []
        for p, part in enumerate(row["parts"]):
            there = f"{at}.parts[{p + 1}]"
            if (resolved := _part(db, part, there, problems)) is not None:
                parts.append(resolved)
        if whole is not None and len(parts) == len(row["parts"]) and sum(x["value"] for x in parts) > whole * 1.005:
            problems.append(f"{at}: the parts add up to more than the whole")
        rows.append({"label": row["label"], "parts": parts})
    return {**block, "rows": rows}


def _part(db, part, where, problems):
    """A charted part reduced to its label, record and value, plus a note when it carries one."""
    if not _shape(part, "part", where, problems) or (figure := _figure(db, part, where, problems)) is None:
        return None
    resolved = {"label": part["label"], "record": figure[0], "value": figure[1]}
    if "note" in part:
        if not _text(part["note"]):
            problems.append(f"{where}: note must be a nonblank string")
            return None
        resolved["note"] = part["note"]
    return resolved


def _node(node, where, problems):
    """A flow's source or destination: a label, an optional note and optional named items."""
    if not _shape(node, "node", where, problems):
        return None
    if not _text(node["label"]) or ("note" in node and not _text(node["note"])) or (
            "items" in node and not (isinstance(node["items"], list) and node["items"] and all(map(_text, node["items"])))):
        problems.append(f"{where}: label, note and items must be nonblank strings")
        return None
    return dict(node)


def _flow_block(db, block, where, sources, used, problems):
    """A flow from one source through proportional parts, optionally on to a destination."""
    resolved = {k: v for k, v in block.items()}
    resolved["from"] = _node(block["from"], f"{where}.from", problems)
    if "to" in block:
        resolved["to"] = _node(block["to"], f"{where}.to", problems)
    if "unit" in block and not _text(block["unit"]):
        problems.append(f"{where}: unit must be a nonblank string")
    whole = block.get("whole")
    if whole is not None and not _is_number(whole):
        problems.append(f"{where}: whole must be a number")
    if not isinstance(block["parts"], list) or not block["parts"]:
        problems.append(f"{where}: a flow needs at least one part")
        return None
    parts = [_part(db, part, f"{where}.parts[{p + 1}]", problems) for p, part in enumerate(block["parts"])]
    if None in parts:
        return None
    if _is_number(whole) and sum(part["value"] for part in parts) > whole * 1.005:
        problems.append(f"{where}: the parts add up to more than the whole")
    resolved["parts"] = parts
    return resolved


def _figure(db, part, where, problems):
    """The record ID and value of one charted figure, or None after reporting why it cannot be drawn."""
    record = _record(db, part["record"], where, problems)
    if record is None:
        return None
    if record.kind == "Variable":
        if part.keys() & {"value", "as_written", "scale", "quote"}:
            problems.append(f"{where}: a Variable's value is read from the graph; give only record and period")
            return None
        value, periods = record.attributes.get("value"), record.attributes.get("periods")
        if isinstance(value, list):
            if not isinstance(periods, list) or part.get("period") not in periods:
                problems.append(f"{where}: period must be one of {periods}")
                return None
            value = value[periods.index(part["period"])]
        elif "period" in part:
            problems.append(f"{where}: Variable {record.id[:8]} has a single value, not periods")
            return None
        if not _is_number(value):
            problems.append(f"{where}: Variable {record.id[:8]} has no number to draw")
            return None
        return record.id, value
    value, written, scale = part.get("value"), part.get("as_written"), part.get("scale", 1)
    if not _is_number(value) or not _text(written) or not _is_number(scale) or "period" in part:
        problems.append(f"{where}: a figure from a {record.kind} needs value and as_written, and optionally scale")
        return None
    pattern = r"(?<![\d.,])" + re.escape(written.strip()) + r"(?![\d]|[.,]\d)"
    if record.kind == "Source":  # A document: the figure sits in a passage quoted from its text.
        if not _in_document(db, record, part.get("quote")):
            problems.append(f"{where}: a figure from a document needs quote, exact text of document {record.id[:8]}")
            return None
        if not re.search(pattern, part["quote"]):
            problems.append(f'{where}: "{written}" does not appear in the quote')
            return None
    elif "quote" in part:
        problems.append(f"{where}: quote is for a figure from a document; a {record.kind}'s is found in its own text")
        return None
    elif not any(re.search(pattern, text) for text in _evidence(db, record)):
        problems.append(f'{where}: "{written}" does not appear in record {record.id[:8]} or the passages it cites')
        return None
    parsed = _parse(written)
    if parsed is None or abs(parsed * scale - value) > 0.005 * abs(value):
        problems.append(f'{where}: "{written}" times scale {scale} is not the value {value}')
        return None
    return record.id, value


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse(written):
    """The number in a figure as written, such as "$193,479", "22%" or "(1.5)"; None when it is not one."""
    text = written.strip()
    negative = text.startswith(("-", "−", "("))
    try:
        number = float(re.sub(r"[\s$€£%,()−-]", "", text))
    except ValueError:
        return None
    return -number if negative else number


_BLOCKS = {"text": _text_block, "quote": _quote_block, "chart": _chart_block, "flow": _flow_block}
