"""Prepare synthetic reports and replay six frozen responses through the normal feature runner."""

import argparse
import json
from pathlib import Path

from stated import RecordStore
from stated.feature_runs import run_features


REPORTS = json.loads(Path(__file__).with_name("reports.json").read_bytes())
START, END = "2024-03-31", "2026-03-31"


def prepare(folder, *, replay_only=False):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "research.sqlite"
    subjects = folder / "subjects.txt"
    if path.exists() or subjects.exists():
        raise ValueError("Choose an empty example folder. To resume a replay, omit --prepare-only.")
    with RecordStore(path, layer="frozen-example" if replay_only else "live-example") as db:
        companies = {}
        for company, published, text, _ in REPORTS:
            if company not in companies:
                issuer = f"issuer-{len(companies) + 1}"
                entity = db.create("Entity", text=company, attributes={"issuer_id": issuer}, author_id="example")
                companies[company] = entity.id
            source = db.ingest_source(description=f"{company} annual report, released {published[:10]}",
                                      document_text=text, author_id="example",
                                      attributes={"published": published, "form": "annual"})
            db.create_link(source.id, companies[company], "about", author_id="example")
            db.chunk_source(source.id)
        db.define_feature(key="employees", type="count", author_id="example", units="people",
                          instructions="How many people did this company employ at year end? Give the reported count.")
        db.schedule_feature("employees", every="quarter", start=START)
        db.define_feature(key="hundreds", type="number", author_id="example", units="hundreds of people",
                          instructions="Express the employee count in hundreds.", formula="employees / 100")
    subjects.write_text("".join(identity + "\n" for identity in companies.values()), encoding="utf-8")


class Replay:
    name = "frozen-example"

    def answer(self, prompt, **options):
        matches = [(text, value) for _, _, text, value in REPORTS if text in prompt]
        if len(matches) != 1:
            raise ValueError("Expected exactly one of the six frozen excerpts")
        text, value = matches[0]
        return json.dumps({"quote": text, "value": value})


def replay(folder, limit=None):
    path = folder / "research.sqlite"
    if not path.exists():
        prepare(folder, replay_only=True)
    with RecordStore(path, read_only=True) as db:
        if db.layers()[0].name != "frozen-example":
            raise ValueError("Use a separate folder for the frozen replay.")
    subjects = (folder / "subjects.txt").read_text(encoding="utf-8").splitlines()
    result = run_features(path, ["employees"], subjects, harness=Replay(), reading="single",
                          end=END, forms=["annual"], max_sessions=limit)
    for session in result.sessions:
        if not session.done:
            raise ValueError(session.detail)
    with RecordStore(path, read_only=True) as db:
        return {"requests": sum(session.session for session in result.sessions),
                "pending": result.remaining, "readings": len(db.feature_values("employees").values),
                "checks": sum(len(db.feature_series("employees", identity).checks) for identity in subjects)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true", help="Prepare a new folder for a live run.")
    mode.add_argument("--limit", type=int, help="Stop after this many requests.")
    args = parser.parse_args()
    if args.prepare_only:
        prepare(args.folder)
    else:
        print(json.dumps(replay(args.folder, args.limit)))
