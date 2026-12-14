"""Prepare local proxy statements for comparing CEO bonus readings. No model calls."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil
from urllib.request import urlopen

from stated import RecordStore


# Company, SEC acceptance (UTC), original filing path and SHA-256 of the Stated Markdown.
PROXIES = [
    ("APA Corp", "2026-04-09T18:40:14.000Z", "1841666/000119312526149453/apa-20260409.htm",
     "e683a49ed34796595436568ee6fec22eab88a4e4559454c77d3a6fdd87741a2b"),
    ("RANGE RESOURCES CORP", "2026-03-31T20:30:30.000Z", "315852/000119312526134699/rrc-20260325.htm",
     "fc2510ebf8589fd278c1e86cdccd20a8f7ac7b4c72b2a4309fe624e38e289d95"),
    ("Matador Resources Co", "2026-04-29T20:06:02.000Z", "1520006/000152000626000013/mtdr-20260429.htm",
     "d6737fa0fa8aabad926430f319bcdc02931c998cfc2b8b139d50b534da463940"),
]


def prepare(folder: Path, *, history=False):
    folder.mkdir()
    subjects = {}
    proxies = PROXIES
    if history:
        with Path(__file__).with_name("proxies.csv").open(encoding="utf-8", newline="") as f:
            proxies = list(csv.reader(f))[1:]
    path = folder / "single.sqlite"
    with RecordStore(path, layer="proxy-example") as db:
        definition = Path(__file__).parent / "definitions" / "bonus_weight_on_growth.json"
        feature = db.define_feature(**json.loads(definition.read_bytes()))
        db.schedule_feature(feature.key, every="week", start="2025-01-06" if history else "2026-05-04")
        for company, accepted, filing, digest in proxies:
            with urlopen(f"https://data.statedlabs.com/edgar/data/{filing}.md", timeout=30) as response:
                body = response.read()
            if sha256(body).hexdigest() != digest:
                raise ValueError(f"The published Markdown has changed for {filing}")
            cik = filing.split("/")[0].zfill(10)
            if cik not in subjects:
                subjects[cik] = db.create("Entity", text=company, author_id="example", attributes={"cik": cik}).id
            metadata = {"form": "DEF 14A", "published": accepted,
                        "url": f"https://www.sec.gov/Archives/edgar/data/{filing}"}
            source = db.ingest_source(description=f"{company} DEF 14A", document_text=body.decode("utf-8"),
                                      author_id="example", attributes=metadata)
            db.create_link(source.id, subjects[cik], "about", author_id="example")
            db.chunk_source(source.id)
    (folder / "subjects.txt").write_text("\n".join(subjects.values()) + "\n", encoding="utf-8")
    if history:
        return
    for name in ("targeted", "session"):
        shutil.copyfile(path, folder / f"{name}.sqlite")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--history", action="store_true", help="Prepare one weekly run over all 18 companies.")
    args = parser.parse_args()
    prepare(args.folder, history=args.history)
