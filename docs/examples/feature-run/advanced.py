"""Export nine snapshots for a changing universe and replay one dated Ask turn offline."""

import argparse
import csv
from datetime import date
from itertools import groupby
import json
from pathlib import Path

from stated import RecordStore
from stated.feature_runs import derive_features
from stated.market import memberships
from stated.ui.threads import ThreadStore, run_turn

from example import replay


DATES = ("2024-04-01", "2024-07-01", "2024-10-01", "2025-01-02", "2025-04-01",
         "2025-07-01", "2025-10-01", "2026-01-02", "2026-04-01")
MEMBERS = """issuer_id,security_id,start,end,available
issuer-1,L,2024-04-01,,2024-03-20
issuer-2,H,2024-04-01,2026-01-02,2024-03-20
issuer-3,B,2024-07-01,,2024-09-01
"""
HOURS = {
    2023: (960, None, 210),
    2024: (1450, 0, 420),
    2025: (1740, 180, 430),
}
CUTOFF = "2025-04-01"
QUESTION = "How many annual training hours per reported employee did Larch Mills have?"


def ingest(db, name, text, published):
    return db.ingest_table(description=name, table_text=text, author_id="example",
                           attributes={"published": published}).id


def prepare(folder):
    folder.mkdir(parents=True)
    replay(folder)
    path = folder / "research.sqlite"
    subjects = (folder / "subjects.txt").read_text(encoding="utf-8").splitlines()
    with RecordStore(path) as db:
        calendar = ingest(db, "Snapshot dates", "date\n" + "\n".join(DATES), "2024-03-20")
        membership = ingest(db, "Membership intervals", MEMBERS, "2024-03-20")
        db.define_feature(key="training_hours", type="number", min=0, units="hours", author_id="example",
                          instructions="Annual hours spent on training.")
        db.define_feature(key="hours_per_person", type="number", units="hours per person", author_id="example",
                          instructions="Divide latest annual hours by latest reported headcount.",
                          formula="training_hours / employees")
        for year, hours in HOURS.items():
            rows = "".join(f"issuer-{index},{year},{value if value is not None else ''}\n"
                           for index, value in enumerate(hours, 1))
            source = ingest(db, f"Training in {year}", "issuer_id,year,hours\n" + rows,
                            f"{year + 1}-03-31T16:00:00Z")
            db.import_feature("training_hours", source, author_id="example", identity={"issuer_id": "issuer_id"},
                              value="hours", period="year", units="hours", nulls="unknown")
    derive_features(path, subjects, author_id="example")
    return path, subjects, calendar, membership


def snapshots(db, subjects, calendar, membership):
    issuers = {db.read(identity).attributes["issuer_id"]: identity for identity in subjects}
    daily = db.feature_table(["employees", "training_hours", "hours_per_person"], subjects,
                             start=DATES[0], end=DATES[-1])
    rows = {(row[0], row[2]): dict(zip(daily.columns, row, strict=True)) for row in daily.rows}
    for member in memberships(db, calendar=calendar, membership=membership):
        row = rows[issuers[member.issuer_id], member.date]
        yield {"security_id": member.security_id, "issuer_id": member.issuer_id,
               "membership_known": member.membership_known, **row}


def coverage(panel):
    for day, group in groupby(panel, key=lambda row: row["date"]):
        rows = list(group)
        present = [row for row in rows if row["hours_per_person"] is not None]
        available = [row["hours_per_person_available"] for row in present if row["hours_per_person_available"]]
        ages = [(date.fromisoformat(day) - date.fromisoformat(row["employees_checked"])).days for row in present]
        yield {"date": day, "eligible": len(rows), "covered": len(present), "missing": len(rows) - len(present),
               "max_days_since_headcount_check": max(ages, default=None),
               "precise_times": len(available), "latest_evidence": max(available, default=None)}


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class HistoricalReplay:
    name = "frozen-example"

    def __init__(self, subject):
        self.subject = subject

    def run(self, prompt, *, env, **options):
        if QUESTION not in prompt or env["STATED_READ_ONLY"] != "1" or env["STATED_FETCH"] != "0":
            raise ValueError("Expected a read-only offline Ask session")
        with RecordStore(env["STATED_DB"], read_only=True, as_of=env["STATED_AS_OF"]) as db:
            result = db.feature_values("hours_per_person", entity_id=self.subject).values[-1]
            sources = [{"record": item["source_id"], "quote": item["quote"]} for item in result["evidence"]]
            if db.read(self.subject).text != "Larch Mills" or len(sources) != 2 or result["value"] != 10:
                raise ValueError("Unexpected reading for the historical question")
        part = {"label": "Training", "record": result["id"]}
        return json.dumps({"title": "Training at Larch Mills",
                           "body": "The latest annual hours and headcount [1] [2] give 10 hours per employee [3].",
                           "sources": sources + [{"record": result["id"]}],
                           "blocks": [{"type": "chart", "unit": "hours per person",
                                       "rows": [{"label": "Larch Mills", "parts": [part]}]}]})


def ask(path, subject):
    before = path.read_bytes()
    store = ThreadStore(path.with_name("research.threads.sqlite"))
    harness = HistoricalReplay(subject)
    thread = store.create_thread(QUESTION, harness=harness.name)
    turn = store.start_turn(thread, QUESTION, as_of=CUTOFF)
    run_turn(store, turn, db_path=path, harness=harness)
    if path.read_bytes() != before:
        raise ValueError("Ask changed the graph")
    result = store.thread(thread)["turns"][-1]
    if result["status"] != "done":
        raise ValueError(result["error"])
    return result["answer"]


def main(folder):
    path, subjects, calendar, membership = prepare(folder)
    with RecordStore(path, read_only=True) as db:
        panel = list(snapshots(db, subjects, calendar, membership))
    write_csv(folder / "panel.csv", panel)
    write_csv(folder / "coverage.csv", list(coverage(panel)))
    answer = ask(path, subjects[0])
    (folder / "answer.json").write_text(json.dumps(answer, indent=2) + "\n", encoding="utf-8")
    return answer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="New folder for this run")
    args = parser.parse_args()
    print(main(args.folder)["body"])
