"""Keep the same simulated market and conventional controls while adding one component at a time."""

import json
from pathlib import Path
import sys

from example import BOOKS, SEED, calendar, prepare
from stated import RecordStore
from stated.risk.panel import panel
from stated.risk.reports import save
from stated.risk.residuals import unnamed
from stated.risk.scoring import Evaluation
from stated.demo import define_disclosure
from stated.disclosures import record_disclosure
from stated.risk.deals import deals
from stated.risk.events import Results, schedules
from stated.risk.structure import Pair, customers, revenue


def relationships(db, path, days):
    ids = {r.attributes["issuer"]: r.id for r in db.list_records(kind="Entity", limit=100).records}
    customer, deal = "customer_concentration", "proposed_acquisitions"
    for key in (customer, deal):
        define_disclosure(db, key, start=days[0], author_id="simulation")

    def change(key, day, subject, other, text, fields):
        with RecordStore(path, as_of=day) as dated:
            source = dated.ingest_source(description="Simulated press release", document_text=text,
                                         attributes={"published": day + "T14:00:00Z"}, author_id="simulation")
            update = {"other_id": ids[other], "text": text, "attributes": fields,
                      "citations": [{"source_id": source.id, "quote": text}]}
            record_disclosure(dated, key, ids[subject], text=text, changes=[update], author_id="simulation")

    change(customer, days[3], "I1", "I2", "Issuer 2 provided 40% of sales in 2024.",
           {"named": True, "period": "2024", "value": .4})
    terms = {"status": "proposed", "announced": days[20], "cash_per_share": 30,
             "currency": "USD", "shares_per_share": 0.5}
    change(deal, days[20], "I3", "I4", "Issuer 3 offered $30 and half a share for Issuer 4.", terms)
    change(deal, days[100], "I3", "I4", "The parties withdrew the offer.",
           terms | {"status": "terminated", "resolved": days[100]})


def notices(db, days, base):
    key = "next_results_session"
    db.define_feature(key=key, instructions="Next trading session affected by announced results.",
                      type="date", author_id="simulation")
    rows = [f"I1,{i},{days[i-4]}T14:00:00Z,{days[i]}" for i in range(8, len(days), 10)]
    table = db.ingest_table(description="Simulated announcements",
                            table_text="issuer,period,available,session\n" + "\n".join(rows) + "\n",
                            attributes={"published": "2024-12-31T00:00:00Z"}, author_id="simulation")
    db.import_feature(key, table.id, author_id="simulation", identity={"issuer": "issuer"}, period="period",
                      value="session", published="available")
    return schedules(db, base, key, calendar=days, identity="issuer")


def main(folder):
    folder.mkdir(parents=True)
    path = folder / "research.sqlite"
    days = calendar()
    rules = Evaluation(days[40], days[-1])
    with RecordStore(path) as db:
        mix, sector, size, inputs = prepare(db, path, days)
        relationships(db, path, days)
        prices = {(day, "S03"): (60, day + "T20:00:00Z") for day in days}
        base = panel(db, industries={"sector": sector}, styles={"size": size}, **inputs)
        events = notices(db, days, base)
        for label, candidate in [
            ("Revenue", revenue(db, base, mix)),
            ("Similarity", revenue(db, base, mix, similarity=True)),
            ("Customer", customers(db, base, {"sales": Pair("I1", "I2")}, identity="issuer")),
            ("Deal", deals(db, base, {"offer": Pair("I3", "I4")}, prices=prices, identity="issuer")),
            ("Results", Results(events, {})),
            ("Results with peers", Results(events, {"S01": ["S02"]})),
            ("Unnamed", unnamed(base, window=30)),
        ]:
            report = save(path, base, candidate, rules, portfolios=BOOKS, label=label,
                          inputs={"seed": SEED, "tables": inputs, "mix": mix["Power"].feature})
            scores = json.loads((report / "summary.json").read_bytes())["scores"]
            for horizon in ("1", "21"):
                for family, row in scores[horizon].items():
                    diff = row["candidate_minus_baseline"]
                    print(label, horizon, family, diff["paired"], f"{diff['mean_diff']:.6f} ({diff['se']:.6f})")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
