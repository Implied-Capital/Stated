"""A fully invented market with a known cross-sectional coefficient and changing common shocks."""

from datetime import date, timedelta
import json
from pathlib import Path
import sys

import numpy as np

from stated import RecordStore
from stated.exposures import ExposureSpec
from stated.factor_reports import freeze, run
from stated.factors import Experiment
from stated.risk.map import generate
from stated.risk.panel import panel
from stated.risk.reports import save
from stated.risk.scoring import Evaluation


SEED = 38
AUTHOR = "simulation"
LINES = ("Power", "Services")
BOOKS = {"spread": {"S01": 0.5, "S02": -0.5}, "pair": {"S03": 0.5, "S04": 0.5}}


def revenue(db, path, companies, weights):
    key = "business_mix"
    definition = db.define_feature(key=key, type="number", categories=list(LINES),
                                   instructions="Share of simulated revenue by line.", author_id=AUTHOR)
    with RecordStore(path, as_of="2024-12-30") as dated:
        for i, company in enumerate(companies):
            text = f"Issuer {i} earned {weights[i]}% from Power and {100-weights[i]}% from Services."
            source = dated.ingest_source(description=f"Illustrative sales {i}", document_text=text,
                                         attributes={"published": "2024-12-30T14:00:00Z"}, author_id=AUTHOR)
            records, links = [], []
            for line, value in zip((*LINES, "total"), (weights[i] / 100, 1 - weights[i] / 100, 1)):
                attrs = ({"feature": definition.id, "key": key} if line == "total" else
                         {"set": definition.id, "member": line, "key": key + ":" + line, "kind": key})
                records.append({"ref": line, "kind": "Variable", "text": text, "attributes": attrs | {"value": value},
                                "citations": [{"source_id": source.id, "quote": text}]})
                links.append({"from_id": line, "to_id": company.id, "relation": "about"})
            dated.contribute(records=records, links=links, author_id=AUTHOR)
    return {line: ExposureSpec(definition.id, identity="issuer", member=line) for line in LINES}


def prepare(db, path, days):
    rng = np.random.default_rng(SEED)
    ids = range(32)
    weights = rng.integers(5, 96, size=len(ids)).tolist()
    companies = [db.create("Entity", text=f"Issuer {i}", attributes={"issuer": f"I{i}"}, author_id=AUTHOR)
                 for i in ids]
    mix = revenue(db, path, companies, weights)

    def source(header, rows):
        return db.ingest_table(description="Simulation " + header, table_text=header + "\n" + "\n".join(rows) + "\n",
                               attributes={"published": "2024-12-31T00:00:00Z"}, author_id=AUTHOR).id

    def series(key, values):
        definition = db.define_feature(key=key, instructions="Simulated " + key, type="number", author_id=AUTHOR)
        table = source("id,period,available,value", [f"I{i},2024,2024-12-31T14:00:00Z,{values[i]}" for i in ids])
        db.import_feature(key, table, author_id=AUTHOR, identity={"issuer": "id"}, period="period",
                          value="value", published="available")
        return ExposureSpec(definition.id, identity="issuer")

    sector = series("sector", [i % 2 for i in ids])
    size = series("size", [i + 1 for i in ids])
    rows = []
    for t, day in enumerate(days[1:]):
        market, industry, style, power = rng.normal(0, [0.007, 0.01, 0.004, 0.018])
        noise = rng.normal(0, 0.012, size=len(ids))
        for i in ids:
            y = market + industry * (i % 2) + style * (i - 16) / 10 + power * weights[i] / 100 + noise[i]
            if t == 0:
                y = 0.001 + 0.02 * (i % 2) + 0.013 * weights[i] / 100
            rows.append(f"{day},S{i:02d},{y},total_simple_usd,{day}T21:00:00Z")
    inputs = dict(
        membership=source("issuer_id,security_id,start,end,available",
                          [f"I{i},S{i:02d},{days[0]},,2024-12-31" for i in ids]),
        calendar=source("date,close", [f"{day},{day}T21:00:00Z" for day in days]),
        tradability=source("date,security_id,tradable,available",
                           [f"{day},S{i:02d},true,{day}T10:00:00Z" for day in days for i in ids]),
        returns=source("date,security_id,return,convention,available", rows), convention="total_simple_usd")
    return mix, sector, size, inputs


def display_inputs(db, session, days):
    companies = {}
    for i, security in enumerate(session.securities):
        lines = []
        for line in LINES:
            record = db.read(session.diagnostics["readings"]["industry:" + line][security])
            lines.append([line, round(record.attributes["value"] * 100), record.attributes["citations"][0]["quote"]])
        companies[security] = {"ticker": security, "name": f"Issuer {i}", "sector": f"group_{i % 2}",
                               "industry": "simulation", "as_of": "2024-12-31", "cap": i + 1,
                               "reports": [["2024-12-30", lines]]}
    return {"dates": [days[40], days[80], days[-1]], "companies": companies,
            "mix_factors": ["industry:" + line for line in LINES]}


def calendar():
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(180)]
    return [d.isoformat() for d in dates if d.weekday() < 5][:122]


def main(folder):
    folder.mkdir(parents=True)
    path = folder / "research.sqlite"
    days = calendar()
    rules = Evaluation(days[40], days[-1])
    with RecordStore(path) as db:
        mix, sector, size, inputs = prepare(db, path, days)
        experiment = Experiment(mix["Power"], (sector, size))
        plan = freeze(db, experiment, holdout=days[41], seed=SEED, trials=19, sector=0)
        trial = run(db, plan, **inputs)
        record = json.loads((trial / "trial.json").read_bytes())
        if record["status"] != "complete":
            raise ValueError(record)
        first = json.loads((trial / "diagnostics.json").read_bytes())[0]["fit"]["factor_return"]
        baseline = panel(db, industries={"sector": sector}, styles={"size": size}, **inputs)
        candidate = panel(db, industries=mix, styles={"size": size}, **inputs)
        report = save(path, baseline, candidate, rules, portfolios=BOOKS, label="Simulated revenue mix",
                      inputs={"seed": SEED, "sources": record["source_hashes"], "trial": trial.name})
        metadata = display_inputs(db, candidate.sessions[0], days)
        (folder / "display.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        generate(report, metadata, folder / "risk-map")
    summary = json.loads((report / "summary.json").read_bytes())
    print(f"First factor return {first:.6f} · {len(days)} closes · Risk report {report}")
    for horizon in ("1", "21"):
        for family, scores in summary["scores"][horizon].items():
            diff = scores["candidate_minus_baseline"]
            print(horizon, family, diff["paired"], f"QLIKE difference {diff['mean_diff']:.6f} SE {diff['se']:.6f}")
    return trial, report


if __name__ == "__main__":
    main(Path(sys.argv[1]))
