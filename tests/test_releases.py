from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stated.releases import read_release


GROWTH = "organic_revenue_growth"
MIX = "business_mix"
PG = "0000080424"
DISNEY = "0001744489"
IDS = {GROWTH: "d8f48830-25d2-4f58-8598-226a502d1e0f", GROWTH + "_basis": "56da8cbc-5ea7-4616-b3ba-84688f70b701",
       MIX: "70a2cffd-0f16-494c-aca1-1354450c4de9"}


def excerpt(path, accession, accepted, quote, start, form="10-K"):
    return {"form": form, "document": form, "accession": accession, "accepted": accepted,
            "source": "https://www.sec.gov/Archives/" + path, "path": path + ".md", "quote": quote,
            "start_byte": start, "end_byte": start + len(quote.encode())}


def growth():
    accepted = "2026-10-22T20:10:33Z"
    evidence = excerpt("edgar/data/80424/000008042426000256/pg-20260930.htm", "0000080424-26-000256",
                       accepted, "Organic sales, which exclude the impacts of acquisitions and divestitures "
                       "and foreign exchange, increased 4.0% versus the prior year period.", 59614, "10-Q")
    return {"cik": PG, "date": "2026-10-22", "available": accepted, "period": "FY2027Q1", "value": 0.04,
            "basis": "company_reported", "definition": IDS[GROWTH], "written": "2026-12-03T14:04:28Z",
            "text": "Organic revenue grew 4%.", "evidence": [evidence]}


def mix():
    accepted = "2025-11-13T11:44:29Z"
    lines = [("live_entertainment_sports_parks", 0.38, 172735, "The Experiences segment primarily generates revenue"),
             ("streaming_studios", 0.35, 12781, "Disney+: a global direct-to-consumer (DTC) service"),
             ("tv_networks_broadcasting", 0.27, 170276, "Linear Networks, which primarily generates revenue")]
    members = []
    for name, value, start, quote in lines:
        evidence = excerpt("edgar/data/1744489/000174448925000155/dis-20250927.htm", "0001744489-25-000155",
                           accepted, quote, start)
        members.append({"member": name, "value": value, "since": "2025-12-31", "evidence": [evidence]})
    return {"cik": DISNEY, "date": "2025-12-31", "available": accepted, "period": None, "value": 1.0,
            "members": members, "definition": IDS[MIX], "written": "2026-12-11T05:16:05Z",
            "text": "Disney business mix.", "evidence": [item["evidence"][0] for item in members]}


def fixture(folder, key, rows):
    """Reduced examples from data.statedlabs.com/features/ through 2026-12-10 (Stated, CC BY 4.0).
    Excerpts are shortened; test instructions and explanations stand in for the originals."""
    cik = rows[0]["cik"]
    categories = [item["member"] for item in mix()["members"]] if key == MIX else None
    base = {"key": key, "id": IDS[key], "type": "number", "instructions": "Measure the share.", "units": "fraction",
            "written_at": "2026-12-01T00:00:00Z", "min": 0 if key == MIX else -1, "max": 1 if key == MIX else None,
            "categories": categories}
    definitions = {key: base}
    if key == GROWTH:
        basis = key + "_basis"
        definitions[basis] = base | {"id": IDS[basis], "key": basis, "type": "category", "min": None, "units": None,
                                     "categories": ["company_reported", "assembled"]}
    (folder / "companies").mkdir(exist_ok=True)
    (folder / "release.json").write_text(json.dumps({"feature": key, "model": "example", "through": "2026-12-10",
        "definitions": {name: IDS[name] for name in definitions}, "first": "2025-01-01", "companies": 1, "values": len(rows)}))
    (folder / "definition.json").write_text(json.dumps(definitions))
    (folder / "members.json").write_text(json.dumps({"members": [{"cik": cik, "first": "202501", "last": "202610"}]}))
    (folder / "companies" / f"{cik}.json").write_text(json.dumps({"cik": cik, "feature": key, "values": rows}))


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_company_does_not_require_pyarrow_or_drop_unknowns(self):
        unknown = growth() | {"date": "2026-09-30", "value": None, "available": None, "basis": None, "evidence": []}
        fixture(self.folder, GROWTH, [unknown, growth()])
        with patch.dict("sys.modules", {"pyarrow": None, "pyarrow.parquet": None}):
            release = read_release(self.folder, cik=PG)
            self.assertEqual(release.summary()["unknown"], 1)
            self.assertEqual(release.rows, [unknown, growth()])
            with self.assertRaisesRegex(RuntimeError, "PyArrow"):
                read_release(self.folder)

    def test_bulk_dates_and_company_json_agree_and_counts_are_checked(self):
        try:
            import pyarrow as arrow
            import pyarrow.parquet as parquet
        except ImportError:
            self.skipTest("Install the published extra for the Parquet comparison")
        fixture(self.folder, MIX, [mix()])
        row = mix()
        row.update(date=date.fromisoformat(row["date"]), written=datetime.fromisoformat(row["written"]))
        parquet.write_table(arrow.Table.from_pylist([row]), self.folder / "values.parquet")
        bulk = read_release(self.folder)
        self.assertEqual(bulk, read_release(self.folder, cik=DISNEY))
        self.assertEqual((bulk.summary()["members"], bulk.summary()["values"]), (3, 1))
        fixture(self.folder, MIX, [mix(), mix()])
        with self.assertRaisesRegex(ValueError, "count"):
            read_release(self.folder)

    def test_rejects_bad_identity_date_availability_and_members(self):
        for changes, error in [({"definition": IDS[GROWTH]}, "definition"), ({"date": "2025-09-30"}, "after"),
                               ({"available": None}, "availability"), ({"value": 0.98}, "total"),
                               ({"members": [mix()["members"][0]] * 2}, "duplicate")]:
            with self.subTest(error=error):
                fixture(self.folder, MIX, [mix() | changes])
                with self.assertRaisesRegex(ValueError, error):
                    read_release(self.folder, cik=DISNEY)
        with self.assertRaisesRegex(ValueError, "ten-digit"):
            read_release(self.folder, cik="../release")

    def test_utf8_offsets_and_duplicate_dates(self):
        row = growth()
        row["evidence"][0].update(quote="€", start_byte=0, end_byte=1)
        fixture(self.folder, GROWTH, [row])
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            read_release(self.folder, cik=PG)
        row["evidence"][0]["end_byte"] = 3
        fixture(self.folder, GROWTH, [row, row])
        with self.assertRaisesRegex(ValueError, "duplicated"):
            read_release(self.folder, cik=PG)
