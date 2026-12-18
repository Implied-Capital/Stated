"""Extract the inputs for revenue_quality from annual SEC filings."""

from bisect import bisect_left
from datetime import date, timedelta
import json
from math import isclose
import re

from ..api import Feature
from ..utils.dates import _source_time
from ..features import _values
from ..features.execution import run_features
from ..features.planning import plan_run
from ..utils.frames import _pandas
from ..agents.harness import ClaudeCode
from ..storage.store import RecordStore

_STATEMENTS = {
    "sales": "Consolidated net sales or revenue.",
    "gross_profit": "Reported gross profit amount, never a margin percentage.",
    "cost_of_sales": "Cost of goods sold or cost of revenue, as a positive amount.",
    "inventory": "Total net inventories on the balance sheet at year end.",
}
_EFFECTS = {
    "price": "Selling price alone.",
    "volume": "Volume alone. Never unit growth or shipment counts.",
    "mix": "Product or geographic mix alone.",
    "price_mix": "Inseparable price and mix. Leave price and mix blank.",
    "volume_mix": "Inseparable volume and mix. Leave volume and mix blank.",
    "acquisitions": "Acquisitions alone, including any explicitly quantified within volume.",
    "divestitures": "Divestitures alone. Use negative for lost sales.",
    "portfolio": "Net acquisitions and divestitures only when inseparable. Leave both components blank.",
    "currency": "Currency translation effect on sales. Exclude constant currency growth itself.",
}
_QUESTIONS = ("Consolidated annual change in net sales due to price, volume, mix, currency, acquisitions "
              "and divestitures, factors affecting organic revenue growth",
              "Consolidated statements of income, net sales revenues, cost of sales and gross profit",
              "Consolidated balance sheets current assets net inventories")


def _fields(db):
    rules = ("Read the latest full fiscal year vs the preceding year. Label the latest FYyyyy. "
             "Only consolidated amounts for the whole company. No arithmetic, inference, segments or quarters. "
             "Report only explicit signed contributions to the change in consolidated annual sales. "
             "Exclude unit rates and profit effects. Use percentage points (2% is 2), or the _usd field "
             "in USD millions if only dollar effects are disclosed. Parentheses mean negative. "
             "Cite the passage containing each figure. Return null when unsupported. ")
    for key, description in _STATEMENTS.items():
        for suffix, year in (("", "Current"), ("_prior", "Prior")):
            yield key + suffix, Feature("rq_" + key + suffix, (rules if key + suffix == "sales" else "")
                                        + year + " fiscal year. " + description, float,
                                        units="USD million", forms=("10-K",), db=db)
    for key, description in _EFFECTS.items():
        for suffix, units in (("", "percentage points"), ("_usd", "USD million")):
            yield key + suffix, Feature("rq_" + key + suffix, description, float, units=units,
                                        forms=("10-K",), db=db)
    yield "embedded", Feature("rq_embedded", "Signed acquisitions impact in percentage points only when "
                              "explicitly included in volume. Otherwise null.", float,
                              units="percentage points", forms=("10-K",), db=db)


_ZERO_LABEL = {
    "volume": r"volume|contributions from volume growth(?: \(\w\))?",
    "price": r"price|pricing",
    "currency": r"(?:foreign )?currency(?: exchange)?",
    "portfolio": r"portfolio(?: / other)?|acquisitions?\s*(?:/|and)\s*divestitures?",
}


def _reported_zero(key, text):
    """Recognize an explicit zero in a sales table, never an arbitrary dash in the passage."""
    label = _ZERO_LABEL.get(key)
    if not label or not re.search(r"\b(?:sales|revenues?)\b", text, re.I):
        return False
    zero = {"flat", "—%", "–%", "-%"}
    header = previous = []
    for line in text.lower().splitlines():
        if not line.startswith("|"):
            header = previous = []
            continue
        cells = [cell.strip().strip("*") for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        if all(re.fullmatch(":?-+:?", cell) for cell in cells):
            header = previous
            continue
        previous = cells
        if re.fullmatch(label, cells[0]):
            # First reported column only. Other comparisons may show a different year.
            if cells[1] in zero or (cells[1:3] == ["", "flat"] and not any(cells[3:])):
                return True
        if cells[0] in ("total", "consolidated net sales", "consolidated sales") and len(header) == len(cells):
            for heading, cell in zip(header, cells):
                if cell in zero and re.fullmatch(label, heading.split(": ")[-1]):
                    return True
    return False


def _support(values, passages):
    """Supplement a misplaced citation only when the same passage corroborates the group."""
    given = {k[3:]: v for k, v in values.items() if k.startswith("rq_")}
    added = {}
    sales = {"sales", "sales_prior"}
    drivers = {k for k in given if k.removesuffix("_usd") in _EFFECTS}

    def matches(key, text):
        return _contains_amount(key, given[key][0], text)

    def sales_pair(text):
        return any(re.search(r"\b(?:sales|revenues?)\b", line, re.I)
                   and all(matches(k, line) for k in sales) for line in text.splitlines())

    def breakdown(text):
        kinds = {k.removesuffix("_usd") for k in drivers}
        if not (kinds & {"price", "price_mix"} and kinds & {"volume", "volume_mix"}):
            return False
        # Keep the figures together in one table or paragraph. Exclude unrelated
        # quantities (e.g. dollar amounts that happen to equal a percentage).
        for block in text.split("\n\n"):
            if not (re.search(r"\b(?:sales|revenues?)\b", block, re.I)
                    and re.search(r"\b(?:prices?|pricing)\b", block, re.I)
                    and re.search(r"\bvolumes?\b", block, re.I)):
                continue
            rates = " ".join(re.findall(r"(?<![\d.,])\d+(?:\.\d+)?(?=\)?\s*(?:%|percent|pts?\b))", block, re.I))
            if all(matches(k, block if k.endswith("_usd") or not given[k][0] else rates) for k in drivers):
                return True
        return False

    for keys, check in ((sales, sales_pair), (drivers, breakdown)):
        if not keys <= given.keys() or len({abs(given[k][0]) for k in keys if given[k][0]}) < 2:
            continue
        missing = {k for k in keys if not any(matches(k, passages[i - 1]) for i in given[k][1])}
        if not missing:
            continue
        # Keep the model's citations (e.g. headings) and add a source passage, never edit a number.
        for i, text in enumerate(passages, 1):
            if check(text):
                for k in missing:
                    added["rq_" + k] = [i]
                break
    return added


def _contains_amount(key, value, text):
    """A magnitude check only. A nearby figure can still describe the wrong subject or period."""
    if value == 0 and _reported_zero(key, text):
        return True
    money = key.removesuffix("_prior") in _STATEMENTS or key.endswith("_usd")
    scales = (1, .001, .000001, 1000) if money else (1,)
    numbers = re.findall(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", text)
    return any(isclose(float(n.replace(",", "")) * scale, abs(value), rel_tol=1e-6)
               for n in numbers for scale in scales)


def _filings(store, companies, start, days):
    since = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    reports = {}
    for entity, company in companies.items():
        page = store.sources_about(entity, forms=("10-K",), since=since, limit=1000)
        if page.has_more:
            raise ValueError("Narrow the date range to at most 1,000 annual filings per issuer")
        for doc in page.records:
            attrs = doc.attributes
            stamp = _source_time(attrs)
            if not stamp:
                raise ValueError(f"Missing publication timestamp on {doc.id}")
            i = bisect_left(days, stamp.date().isoformat())
            if i == len(days):
                continue
            period = f"FY{attrs.get('fiscal_year')}"
            if not re.fullmatch(r"FY[0-9]{4}", period):
                raise ValueError(f"Missing fiscal year on {doc.id}")
            # sources_about uses the same newest-first ordering as the reader.
            reports.setdefault((entity, days[i]), dict(**company, date=days[i], source=doc.id,
                               period=period, available=stamp, url=attrs.get("url"), evidence={}, excluded=[]))
    if not reports:
        raise ValueError("No annual reports filed within the selected cutoffs")
    return reports


def _assemble(store, definitions, reports):
    for key, definition in definitions.items():
        for entity, _, identity, day, raw in _values(store, definition.id):
            row = reports.get((entity, day))
            if row is None:
                continue
            answer = json.loads(raw)
            citations = answer.get("citations", [])
            value = answer.get("value")
            if value is not None:
                row["evidence"][key] = identity
                if (answer.get("period") != row["period"]
                        or any(c["source_id"] != row["source"] for c in citations)
                        or not any(_contains_amount(key, value, c["quote"]) for c in citations)):
                    row["excluded"].append(key)
                    value = None
            row[key] = value
    for row in reports.values():
        if definitions.keys() - row.keys():
            raise ValueError(f"Incomplete group for {row['source']}")
        embedded = row.pop("embedded")
        if embedded is not None and embedded != row["acquisitions"] and "acquisitions" not in row["excluded"]:
            row["excluded"].append("acquisitions")
            row["acquisitions"] = None
        row["volume_includes_acquisitions"] = embedded is not None or "embedded" in row["excluded"]
    return _pandas().DataFrame(reports.values()).sort_values(["date", "cik"]).reset_index(drop=True)


def extract_revenue(tickers=None, *, ciks=None, start, end=None, db=None, workers=4):
    """Read new annual reports at quarter ends. Return the inputs for revenue_quality."""
    fields = dict(_fields(db))
    plan = plan_run(fields["sales"], tickers=tickers, ciks=ciks, start=start, end=end, frequency="quarterly")
    path, days, every = plan.path, plan.days, plan.every
    with RecordStore(path, as_of=days[-1], read_only=True) as store:
        reports = _filings(store, plan.companies, start, days)
    definitions = {}
    with RecordStore(path) as store:
        for key, field in fields.items():
            try:
                definition = store.read_feature(field.name)
            except KeyError:
                definition = store.define_feature(**field._spec())
            if not field._matches(definition) or definition.every not in (None, every):
                raise ValueError(f"Conflicting annual feature {field.name}")
            if not definition.start or definition.start > days[0]:
                definition = store.schedule_feature(definition.id, every=every, start=days[0])
            definitions[key] = definition
    dates = {}
    for entity, day in reports:
        dates.setdefault(entity, []).append(day)
    run = run_features(path, [d.id for d in definitions.values()], dates, harness=ClaudeCode(),
                       workers=workers, forms=["10-K"], reading="group", questions=_QUESTIONS, group_support=_support,
                       start=days[0], end=days[-1], subject_dates=dates)
    if run.remaining:
        failure = next((s.detail for s in run.sessions if not s.done), "")
        raise RuntimeError(f"Rerun to resume {run.remaining} pending readings. {failure}")
    with RecordStore(path, as_of=days[-1], read_only=True) as store:
        table = _assemble(store, definitions, reports)
    table.attrs["usage"] = run.usage
    return table
