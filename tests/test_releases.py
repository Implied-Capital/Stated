from contextlib import redirect_stdout
from datetime import date, datetime
from hashlib import sha256
import gzip
from importlib.resources import files
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from stated import LayerWriter, RecordStore
from stated.cli import main
from stated.demo import EXAMPLE
from stated.features import derive
from stated.base_daily import build_update
from stated.base_release import build
from stated.pull import BASE, _listing, pull, start_from_catalog
from stated.releases import read_release
from stated.ui.server import App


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
    return {"cik": PG, "company": "PROCTER & GAMBLE Co", "tickers": ["PG"],
            "date": "2026-10-22", "available": accepted, "period": "FY2027Q1", "value": 0.04,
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
    return {"cik": DISNEY, "company": "Walt Disney Co", "tickers": ["DIS"],
            "date": "2025-12-31", "available": accepted, "period": None, "value": 1.0,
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
                               ({"company": " "}, "company"), ({"tickers": "DIS"}, "tickers"),
                               ({"tickers": [None]}, "tickers"), ({"tickers": [""]}, "tickers"),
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


class BaseReleaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"STATED_SERVICE": "0", "STATED_FETCH": ""}))
        self.base = self.folder / "base.sqlite"
        self.catalog = self.folder / "catalog.sqlite"
        self.output = self.folder / "candidate"
        self.batches = []
        writers = [LayerWriter(path, name="base", version="1", author_id="test", catalog=path == self.catalog)
                   for path in (self.base, self.catalog)]
        for feature, row in ((GROWTH, growth()), (MIX, mix())):
            folder = self.folder / feature
            folder.mkdir()
            fixture(folder, feature, [row])
            self.batches.append((folder, row["cik"]))
            company = str(uuid5(NAMESPACE_URL, row["cik"]))
            body = bytearray(b" " * max(item["end_byte"] for item in row["evidence"]))
            for item in row["evidence"]:
                body[item["start_byte"]:item["end_byte"]] = item["quote"].encode()
            entry = row["evidence"][0]
            for writer in writers:
                writer.entity(company, feature, {"cik": row["cik"]})
                writer.source(str(uuid5(NAMESPACE_URL, entry["source"])), "Report", body.decode(), about=[company],
                              attributes={"cik": row["cik"], "url": entry["source"], "accession": entry["accession"],
                                          "published": entry["accepted"], "form": entry["form"], "document": entry["document"]})
        for writer in writers:
            writer.seal()

    def reader(self, name):
        path = self.folder / name
        path.write_bytes(self.catalog.read_bytes())
        store = self.enterContext(RecordStore(path))
        store.start_own_layer()
        return store

    def skyworks(self, *, wrong_company=False):
        """Stand in for the complete filings with text padded to the original byte positions."""
        example = json.loads(EXAMPLE.read_bytes())
        bodies, entries = {}, {}
        for doc in example["documents"].values():
            source = doc["original_id"]
            body = bodies.setdefault(source, bytearray())
            start, end = doc["original_start_byte"], doc["original_end_byte"]
            body.extend(b" " * max(0, end - len(body)))
            body[start:end] = doc["excerpt"].encode()
            entries[source] = doc
        for doc in example["documents"].values():
            doc["original_sha256"] = sha256(bodies[doc["original_id"]]).hexdigest()
        for path in (self.catalog, self.base):
            writer = LayerWriter(path.with_suffix(".new"), name="base", version="1", author_id="test",
                                 catalog=path == self.catalog)
            with RecordStore(self.base, read_only=True) as original:
                for entity in original.list_records(kind="Entity").records:
                    writer.entity(entity.id, entity.text, entity.attributes)
                    for source in original.sources_about(entity.id).records:
                        writer.source(source.id, source.text, original.read_source_text(source.id),
                                      attributes=source.attributes, about=[entity.id])
            for cik, (identity, name) in example["companies"].items():
                code = "0000000011" if wrong_company and cik == "0000320193" else cik
                writer.entity(identity, name, {"cik": code})
            for source, doc in entries.items():
                attrs = {key: doc[key] for key in ("form", "published", "accession", "url")}
                writer.source(source, "Filing", bodies[source].decode(), attributes=attrs | {"cik": example["subject"]},
                              about=[example["companies"][example["subject"]][0]])
            writer.seal()
            path.with_suffix(".new").replace(path)
        self.example = self.folder / "example.json"
        self.example.write_text(json.dumps(example))
        self.enterContext(patch("stated.demo.EXAMPLE", self.example))
        return example

    def test_bulk_selection_records_complete_omissions_and_source_hashes(self):
        try:
            import pyarrow as arrow
            import pyarrow.parquet as parquet
        except ImportError:
            self.skipTest("install the published extra")
        from hashlib import sha256
        directory = self.folder / MIX
        rows = [mix(), mix() | {"cik": "0000000001"}]
        for row in rows:
            row.update(date=date.fromisoformat(row["date"]), written=datetime.fromisoformat(row["written"]))
        path = directory / "values.parquet"
        parquet.write_table(arrow.Table.from_pylist(rows), path)
        metadata = directory / "release.json"
        metadata.write_text(json.dumps(json.loads(metadata.read_bytes()) | {"companies": 2, "values": 2}))
        selection = MIX + ":0000000001"
        digest = sha256(path.read_bytes()).hexdigest()
        for exclusion in ([MIX + ":0000000002"], [selection, MIX + ":" + DISNEY], [selection, selection],
                          [MIX + ":1"]):
            with self.assertRaises(ValueError):
                build(self.base, self.output, [(directory, None)], exclude=exclusion)
            self.assertFalse(self.output.exists())
        with self.assertRaisesRegex(ValueError, "bulk batch"):
            build(self.base, self.output, self.batches, exclude=[selection])
        self.assertFalse(self.output.exists())
        manifest = build(self.base, self.output, [(directory, None)], exclude=[selection])
        coverage = manifest["coverage"][0]
        self.assertEqual(coverage["excluded_issuers"], {"0000000001": 1})
        self.assertEqual(coverage["input_sha256"]["values.parquet"], digest)
        self.assertEqual((coverage["values"], coverage["members"]), (1, 3))
        self.assertIn("--exclude " + selection, (self.output / "BUILD.md").read_text())
        reader = self.enterContext(RecordStore(self.output / "base.sqlite", read_only=True))
        self.assertEqual([item.name for item in reader.layers()], ["base"])
        self.assertEqual(len(reader.feature_values(MIX).values), 1)
        self.assertEqual(sha256(path.read_bytes()).hexdigest(), digest)

    def test_map_with_curated_disclosures_over_original_sources(self):
        example = self.skyworks()
        manifest = build(self.base, self.output, self.batches, skyworks=True)
        last = manifest["coverage"][-1]
        self.assertEqual(last["reading_dates"]["proposed_acquisitions"], ["2025-10-28", "2026-06-12"])
        self.assertEqual(last["source"], "stated/samples/skyworks.json")
        self.assertEqual(last["sha256"], sha256(self.example.read_bytes()).hexdigest())
        self.assertIn("--skyworks", (self.output / "BUILD.md").read_text())
        fresh = self.enterContext(RecordStore(self.output / "base.sqlite", read_only=True))
        reader = self.reader("reader.sqlite")
        self.publish(manifest)
        result = pull(reader, "https://local.test/", open_url=self.fetch)
        self.assertEqual(len(result.applied), 1)
        for feature in (GROWTH, MIX, *example["features"]):
            self.assertEqual(reader.feature_values(feature), fresh.feature_values(feature))
        company = example["companies"][example["subject"]][0]
        with RecordStore(self.folder / "reader.sqlite", as_of="2025-10-27", read_only=True) as before:
            self.assertEqual(before.relationships(company), ())
        with RecordStore(self.folder / "reader.sqlite", as_of="2026-07-09", read_only=True) as after:
            customer, = after.relationships(company, kind="customer")
            source = example["documents"]["annual"]
            citation, = customer.citations
            self.assertEqual(citation, {"source_id": source["original_id"], "quote": source["excerpt"],
                                        "start_byte": source["original_start_byte"], "end_byte": source["original_end_byte"]})
            self.assertEqual(customer.value, 0.67)
            deal, = after.relationships(company, kind="acquisition_target")
            self.assertEqual(deal.other, "Qorvo, Inc.")

    def test_bad_example_text_or_hash_discards_even_the_first_batch(self):
        example = self.skyworks()
        for field, value, message in (("original_sha256", "0" * 64, "hash"), ("excerpt", "incorrect", "excerpt")):
            changed = json.loads(json.dumps(example))
            changed["documents"]["annual"][field] = value
            self.example.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, message):
                build(self.base, self.output, self.batches, skyworks=True)
            self.assertFalse(self.output.exists())

    def test_counterparty_cik_must_match_even_if_name_and_id_agree(self):
        self.skyworks(wrong_company=True)
        with self.assertRaisesRegex(ValueError, "wrong base company"):
            build(self.base, self.output, self.batches, skyworks=True)
        self.assertFalse(self.output.exists())

    def publish(self, manifest, later=False):
        entries = [{"version": "1", "refresh": manifest["refresh"]}]
        if later:
            path = self.output / "next.sqlite"
            writer = LayerWriter(path, name="base", version="2", author_id="test")
            writer.entity(str(uuid5(NAMESPACE_URL, "another")), "Additional issuer")
            writer.seal()
            entries.append({"version": "2", "follows": "1", "file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()})
        (self.output / "versions.json").write_text(json.dumps({"layer": "base", "versions": entries}))

    def fetch(self, request, timeout):
        return (self.output / request.selector.lstrip("/")).open("rb")

    def test_fresh_catalog_and_upgraded_folders_share_one_base_and_keep_personal_work(self):
        with RecordStore(self.base, read_only=True) as store:
            texts = {row.id: store.read_source_text(row.id) for row in store.list_records(kind="Source").records}

        def read(_, source, *, start_byte, end_byte):
            return texts[source].encode()[start_byte:end_byte].decode()

        with patch.object(RecordStore, "read_source_text", read):
            manifest = build(self.catalog, self.output, self.batches)
        self.assertIn(f"{GROWTH}:{PG} {MIX}:{DISNEY}", (self.output / "BUILD.md").read_text())
        self.assertEqual(manifest["coverage"][1]["members"], 3)
        self.assertEqual(manifest["references"], 4)
        address = "https://local.test/"
        path = self.folder / "new.sqlite"
        refresh = manifest["refresh"]
        for field, message in (("catalog_sha256", "hash"), ("anchor", "lacks the listed")):
            self.publish({"refresh": refresh | {field: "0" * 64}})
            with self.assertRaisesRegex(ValueError, message):
                start_from_catalog(path, address, open_url=self.fetch)
            self.assertFalse(path.exists())
        self.publish(manifest, later=True)
        result = start_from_catalog(path, address, open_url=self.fetch)
        self.assertEqual([step.version for step in result.applied], ["2"])
        fresh = self.enterContext(RecordStore(path))
        self.assertEqual([(item.name, item.writable) for item in fresh.layers()], [("workspace", True), ("base", False)])
        self.assertEqual(fresh.read(str(uuid5(NAMESPACE_URL, "another"))).layer, "base")
        reader = self.reader("reader.sqlite")
        mine = reader.create("Entity", text="Personal", author_id="user")
        result = pull(reader, address, open_url=self.fetch)
        self.assertEqual([step.version for step in result.applied], ["1", "2"])
        self.assertEqual(result.applied[0].records["added"], manifest["records_added"])
        self.assertEqual(reader.read(mine.id), mine)
        self.assertEqual(pull(reader, address, open_url=self.fetch).applied, [])
        for feature in (GROWTH, MIX, GROWTH + "_basis"):
            self.assertEqual(reader.read_feature(feature), fresh.read_feature(feature))
            self.assertEqual(reader.feature_values(feature), fresh.feature_values(feature))
        reader.define_feature(author_id="user", key="percent", type="number", instructions="Growth in percent.",
                              formula=GROWTH + " * 100")
        with RecordStore(self.folder / "reader.sqlite", as_of=growth()["date"]) as dated:
            derive(dated, str(uuid5(NAMESPACE_URL, PG)), author_id="user")
        value, = reader.feature_values("percent").values
        self.assertEqual(value["value"], 4)
        with RecordStore(self.catalog, read_only=True) as source:
            self.assertFalse(source.list_features())

    def test_default_catalog_pin_requires_the_exact_public_filing_chain(self):
        release = json.loads((files("stated.catalog") / "base.json").read_bytes())
        version = release["version"]
        day = {"version": version, "file": "day.gz", "follows": "start", "sha256": release["filing_sha256"]}

        def fetch(request, timeout):
            return io.BytesIO(json.dumps({"layer": "base", "versions": [{"version": "start"}, day]}).encode())

        self.assertNotIn("refresh", _listing("https://local.test/", fetch)[2][-1])
        update = _listing(BASE, fetch)[2][-1]["refresh"]
        self.assertEqual(update["version"], version)
        self.assertIn(update["catalog_sha256"], update["catalog"])
        self.assertIn(update["sha256"], update["file"])
        day["sha256"] = "0" * 64
        self.assertNotIn("refresh", _listing(BASE, fetch)[2][-1])

        addition = release["additions"][0]
        day.update(version=addition["version"], sha256=addition["filing_sha256"])
        self.assertEqual(_listing(BASE, fetch)[2][-1]["additions"], [addition])
        self.assertNotIn("additions", _listing("https://local.test/", fetch)[2][-1])
        day["sha256"] = "0" * 64
        self.assertNotIn("additions", _listing(BASE, fetch)[2][-1])

    def test_pull_after_newer_filing_day_preserves_full_documents_and_version(self):
        manifest = build(self.base, self.output, self.batches)
        self.publish(manifest, later=True)
        with RecordStore(self.base) as store:
            store.start_own_layer()
            store.apply_layer_changes(self.output / "next.sqlite", follows="1")
            result = pull(store, "https://local.test/", open_url=self.fetch)
            self.assertEqual((result.was, result.version, result.applied[0].version), ("2", "2", "2"))
            self.assertEqual(store.layers()[1].version, "2")
            self.assertTrue(store.feature_values(MIX).values)
            for doc in store.list_records(kind="Source").records:
                self.assertTrue(store.read_source_text(doc.id))
            self.assertEqual(pull(store, "https://local.test/", open_url=self.fetch).applied, [])

    def test_refuse_conflicts_bad_anchor_and_replacing_the_base_with_an_update(self):
        manifest = build(self.base, self.output, self.batches)
        self.publish(manifest)
        reader = self.reader("reader.sqlite")
        reader.define_feature(author_id="user", key=MIX, type="number", instructions="Personal.")
        with self.assertRaisesRegex(ValueError, "conflicting feature key"):
            pull(reader, "https://local.test/", open_url=self.fetch)
        self.assertEqual([row.key for row in reader.list_features()], [MIX])
        self.assertEqual(reader.read_feature(MIX).instructions, "Personal.")
        self.assertFalse(reader.list_records(kind="Variable").records)
        change = self.folder / "update.sqlite"
        change.write_bytes(gzip.decompress((self.output / manifest["refresh"]["file"]).read_bytes()))
        with self.assertRaisesRegex(ValueError, "use pull"):
            reader.attach_layer(change)
        manifest["refresh"]["anchor"] = "missing"
        self.publish(manifest)
        with self.assertRaisesRegex(ValueError, "lacks the listed"):
            pull(reader, "https://local.test/", open_url=self.fetch)
        self.assertEqual(len(reader.list_records(kind="Source").records), 2)

    def daily_inputs(self):
        manifest = build(self.base, self.output, self.batches)
        seed = self.output / "release.json"
        self.enterContext(patch("stated.base_daily.SEED", seed))
        path = self.output / "base.sqlite"
        with RecordStore(path) as store:
            store.start_own_layer()
            store._db.execute("UPDATE layers SET version = '2026.12.31' WHERE name = 'base'")
        rows = {GROWTH: [growth()], MIX: [mix()]}
        for key in rows:
            directory = self.folder / key
            (directory / "values.parquet").write_bytes(b"test")
            meta = directory / "release.json"
            meta.write_text(json.dumps(json.loads(meta.read_bytes()) | {"through": "2026-12-31"}))

        def parquet(file):
            return rows[file.parent.name]

        self.enterContext(patch("stated.releases._parquet", parquet))
        return manifest, rows, path

    def daily(self, rows, path):
        for key, items in rows.items():
            meta = self.folder / key / "release.json"
            meta.write_text(json.dumps(json.loads(meta.read_bytes()) | {"values": len(items)}))
        return build_update(path, self.folder, self.output, version="2026.12.31")

    def test_daily_readings_arrive_after_filings_with_history_members_and_personal_work_intact(self):
        manifest, rows, path = self.daily_inputs()
        self.assertIsNone(self.daily(rows, path))
        rows[GROWTH].append(growth() | {"date": "2026-12-11", "value": 0.06, "basis": "assembled"})
        rows[MIX].append(mix() | {"date": "2026-12-31", "members": mix()["members"][:2], "value": 0.73})
        update = self.daily(rows, path)
        self.assertEqual(update["records_added"], 4)  # Growth, basis, one retirement and the new mix total.
        self.assertEqual([c["new_readings"] for c in update["coverage"]], [1, 1])
        self.assertIsNone(self.daily(rows, path))
        self.publish(manifest)
        reader = self.reader("user.sqlite")
        address = "https://local.test/"
        pull(reader, address, open_url=self.fetch)
        mine = reader.create("Entity", text="Personal", author_id="me")
        reader._db.execute("UPDATE layers SET version = '2026.12.31' WHERE name = 'base'")
        (self.output / "versions.json").write_text(json.dumps({
            "layer": "base", "versions": [{"version": "2026.12.31", "refresh": update}]}))
        pulled = pull(reader, address, open_url=self.fetch)
        self.assertEqual(pulled.version, pulled.was)
        self.assertEqual(pulled.applied[0].records["added"], 4)
        self.assertEqual(reader.read(mine.id), mine)
        self.assertEqual(pull(reader, address, open_url=self.fetch).applied, [])
        self.assertEqual([x["value"] for x in reader.feature_values(GROWTH).values], [0.04, 0.06])
        self.assertEqual([x["value"] for x in reader.feature_values(GROWTH + "_basis").values],
                         ["company_reported", "assembled"])
        company = str(uuid5(NAMESPACE_URL, DISNEY))
        self.assertEqual(len(reader.relationships(company)), 2)
        with RecordStore(self.folder / "user.sqlite", as_of="2026-12-10", read_only=True) as earlier:
            self.assertEqual(len(earlier.relationships(company)), 3)
            self.assertEqual([x["value"] for x in earlier.feature_values(GROWTH).values], [0.04])

    def test_daily_rejects_partial_inputs_bad_quotes_and_rewrites(self):
        _, rows, path = self.daily_inputs()
        meta = self.folder / MIX / "release.json"
        original = meta.read_bytes()
        meta.write_text(json.dumps(json.loads(original) | {"through": "2026-12-30"}))
        with self.assertRaisesRegex(ValueError, "stable business_mix"):
            self.daily(rows, path)
        meta.write_bytes(original)
        later = growth() | {"date": "2026-12-11"}
        rows[GROWTH] = [later]
        with self.assertRaisesRegex(ValueError, "omits previously"):
            self.daily(rows, path)
        rows[GROWTH] = [growth() | {"value": 0.05}, later]
        with self.assertRaisesRegex(ValueError, "overwrite"):
            self.daily(rows, path)
        rows[GROWTH] = [growth(), later]
        later["evidence"][0]["start_byte"] += 1
        later["evidence"][0]["end_byte"] += 1
        with self.assertRaisesRegex(ValueError, "byte|quote"):
            self.daily(rows, path)
        with RecordStore(path, read_only=True) as reader:
            self.assertEqual([v["value"] for v in reader.feature_values(GROWTH).values], [0.04])

    def test_failed_build_leaves_no_release_and_an_existing_release_is_preserved(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            build(self.base, self.output, self.batches * 2)
        self.assertFalse(self.output.exists())
        with RecordStore(self.folder / "mine.sqlite", layer="map") as store:
            store.attach_layer(self.base)
            store.create("Entity", text="Personal", author_id="user")
        with self.assertRaisesRegex(ValueError, "published layer file"):
            build(self.folder / "mine.sqlite", self.output, self.batches)
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            build(self.base, self.output, self.batches)


class ImportReleaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "builder.sqlite"
        self.db = self.enterContext(RecordStore(self.path, layer="map"))

    def base(self, row, *, duplicates=False, text=None, filing_cik=None):
        with RecordStore(self.folder / "source.sqlite", layer="base") as base:
            self.company = base.create("Entity", text="Issuer", attributes={"cik": row["cik"]}, author_id="test").id
            if duplicates:
                base.create("Entity", text="Other", attributes={"cik": row["cik"]}, author_id="test")
            entry = row["evidence"][0]
            if text is None:
                body = bytearray(b" " * max(item["end_byte"] for item in row["evidence"]))
                for item in row["evidence"]:
                    body[item["start_byte"]:item["end_byte"]] = item["quote"].encode()
                text = body.decode()
            self.source = base.ingest_source(description="Results", document_text=text, author_id="test",
                attributes={"cik": filing_cik or row["cik"], "published": entry["accepted"], "accession": entry["accession"],
                            "document": entry["document"], "form": entry["form"], "url": entry["source"]}).id
            base.export_layer(self.folder / "base.sqlite", version="1")
        self.db.attach_layer(self.folder / "base.sqlite")

    def test_collect_all_passage_errors_without_importing_or_guessing(self):
        row = growth()
        original, = row["evidence"]
        row["evidence"] = [original | {"quote": quote, "start_byte": None, "end_byte": None}
                           for quote in ("cost", "€", "missing")]
        row["evidence"].append(original | {"quote": "bad", "start_byte": 0, "end_byte": 3})
        self.base(row, text="cost € or €")
        fixture(self.folder, GROWTH, [row])
        dry = self.db.import_release(self.folder, cik=PG, dry_run=True)
        self.assertEqual((dry["exception_filings"], dry["exception_text_bytes"]), (1, len("cost € or €".encode())))
        output = io.StringIO()
        before = self.path.read_bytes()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.path), "check-release", str(self.folder),
                                   "--scope", "exceptions", "--cik", PG]), 1)
        result = json.loads(output.getvalue())
        self.assertFalse(result["evidence_ok"])
        self.assertEqual((result["checked"], result["missing_offsets"]), (3, 3))
        duplicate, absent = result["failures"]
        self.assertEqual((duplicate["cik"], duplicate["index"], duplicate["source_id"]), (PG, 1, self.source))
        self.assertIn("start_byte 5, 12", duplicate["error"])
        self.assertIn("quote not found", absent["error"])
        report = self.db.check_release(self.folder, cik=PG, scope="all")
        self.assertEqual(report["checked"], 4)
        self.assertEqual([item["index"] for item in report["failures"]], [1, 2, 3])
        self.assertIn("quote mismatch", report["failures"][-1]["error"])
        self.assertIsNone(self.db.as_of)
        self.assertEqual(self.db.list_features(), ())
        self.assertEqual(self.path.read_bytes(), before)

    def test_cross_issuer_passages_are_checked_on_members_and_heads(self):
        row = mix()
        self.base(row, filing_cik=PG)
        fixture(self.folder, MIX, [row])
        result = self.db.check_release(self.folder, scope="exceptions", cik=DISNEY)
        self.assertEqual((result["checked"], result["filings_checked"], result["missing_offsets"]), (6, 1, 0))
        self.assertTrue(result["evidence_ok"])
        self.assertEqual(result["other_issuer_filings"], [(DISNEY, row["evidence"][0]["accession"])])
        self.assertTrue(result["identity_review_required"])
        review, = result["issuer_review"]
        self.assertEqual(review["passages"], 6)
        self.assertEqual(review["published_issuer"]["company"], row["company"])
        self.assertEqual((review["entity"], review["entity_id"]), ("Issuer", self.company))
        self.assertEqual((review["filing_cik"], review["source_id"]), (PG, self.source))
        line = row["members"][1]
        line["evidence"] = [line["evidence"][0] | {"start_byte": None, "end_byte": None, "quote": "invented"}]
        fixture(self.folder, MIX, [row])
        failure, = self.db.check_release(self.folder, scope="exceptions", cik=DISNEY)["failures"]
        self.assertEqual(failure["member"], line["member"])
        with RecordStore(self.path, as_of=row["date"], read_only=True) as earlier:
            with self.assertRaisesRegex(ValueError, "without a cutoff"):
                earlier.check_release(self.folder, scope="all", cik=DISNEY)

    def test_two_documents_under_one_accession_need_separate_review(self):
        row = growth()
        first, = row["evidence"]
        second = first | {"source": first["source"] + ".ex", "path": first["path"][:-3] + ".ex.md",
                          "document": "EX-99.1", "start_byte": 0, "end_byte": len(first["quote"].encode())}
        row["evidence"].append(second)
        with RecordStore(self.folder / "source.sqlite", layer="base") as base:
            base.create("Entity", text="Catalog", attributes={"cik": PG}, author_id="test")
            for entry in row["evidence"]:
                base.ingest_source(description="Report", document_text=" " * entry["start_byte"] + entry["quote"],
                    author_id="test", attributes={"cik": DISNEY, "published": entry["accepted"],
                    "accession": entry["accession"], "document": entry["document"],
                    "form": entry["form"], "url": entry["source"]})
            base.export_layer(self.folder / "base.sqlite", version="1")
        self.db.attach_layer(self.folder / "base.sqlite")
        fixture(self.folder, GROWTH, [row])
        report = self.db.check_release(self.folder, scope="exceptions", cik=PG)
        self.assertTrue(report["evidence_ok"])
        self.assertEqual(len(report["other_issuer_filings"]), 1)
        self.assertEqual({(r["document"], r["url"]) for r in report["issuer_review"]},
                         {(e["document"], e["source"]) for e in row["evidence"]})

    def test_labels_travel_with_the_reading_without_renaming_the_catalog(self):
        row = growth()
        self.base(row)
        updated = row | {"date": "2026-11-01", "company": "Renamed", "tickers": []}
        fixture(self.folder, GROWTH, [row, updated])
        self.assertFalse(self.db.check_release(self.folder, scope="all", cik=PG)["identity_review_required"])
        (self.folder / "members.json").write_text('{"members":[]}')
        report = self.db.check_release(self.folder, scope="exceptions", cik=PG)
        self.assertTrue(report["identity_review_required"])
        self.assertEqual((report["without_membership"], report["issuer_review"]), ([PG], []))
        self.db.import_release(self.folder, cik=PG)
        self.assertEqual(self.db.import_release(self.folder, cik=PG)["unchanged"], 4)
        for key in (GROWTH, GROWTH + "_basis"):
            values = self.db.feature_values(key).values
            self.assertEqual({value["entity"] for value in values}, {"Issuer"})
            self.assertEqual({value["date"]: value["published_issuer"] for value in values},
                             {item["date"]: {k: item[k] for k in ("cik", "company", "tickers")}
                              for item in (row, updated)})
        fixture(self.folder, GROWTH, [row, updated | {"tickers": ["NEW"]}])
        with self.assertRaisesRegex(ValueError, "conflicting published value"):
            self.db.import_release(self.folder, cik=PG)

    def test_growth_cli_replay_and_inspection(self):
        row = growth()
        self.base(row)
        fixture(self.folder, GROWTH, [row])
        command = ["--db", str(self.path), "import-release", str(self.folder), "--cik", PG]
        output = io.StringIO()
        with redirect_stdout(output), patch("stated.store.RecordStore.read_source_text", side_effect=AssertionError):
            self.assertEqual(main(command + ["--dry-run"]), 0)
        self.assertEqual(json.loads(output.getvalue())["filings"], 1)
        with patch("stated.store.RecordStore.read_source_text", side_effect=AssertionError):
            self.assertEqual(self.db.check_release(self.folder, scope="exceptions", cik=PG)["checked"], 0)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--db", str(self.path), "check-release", str(self.folder),
                                   "--scope", "all", "--cik", PG]), 0)
        self.assertEqual(self.db.list_features(), ())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(command), 0)
        self.assertEqual(self.db.import_release(self.folder, cik=PG)["added"], 0)
        self.assertIsNone(self.db.as_of)
        self.assertEqual(self.db.read_feature(GROWTH).id, IDS[GROWTH])
        self.assertEqual(self.db.feature_values(GROWTH + "_basis").values[0]["value"], "company_reported")
        value, = self.db.feature_values(GROWTH).values
        self.assertEqual((value["period"], value["value"], value["written"]), ("FY2027Q1", 0.04, row["written"]))
        self.assertEqual(value["evidence"][0]["start_byte"], 59614)
        self.assertEqual(App(self.path).record(value["id"])["citations"][0]["source"], self.source)
        daily = self.db.feature_table([GROWTH], start="2026-10-21", end="2026-10-22")
        self.assertIsNone(daily.rows[0][-1])
        self.assertEqual(daily.rows[1][-1], "2026-10-22T20:10:33Z")
        with RecordStore(self.path, as_of="2026-10-21", read_only=True) as earlier:
            self.assertEqual(earlier.feature_values(GROWTH).values, ())
            with self.assertRaisesRegex(ValueError, "without a cutoff"):
                earlier.import_release(self.folder, cik=PG)
        fixture(self.folder, GROWTH, [row | {"value": 0.09}])
        with self.assertRaisesRegex(ValueError, "conflicting published value"):
            self.db.import_release(self.folder, cik=PG)

    def test_incompatible_existing_basis_rolls_back_the_whole_import(self):
        row = growth()
        self.base(row)
        fixture(self.folder, GROWTH, [row])
        personal = self.db.define_feature(author_id="reader", key=GROWTH + "_basis", type="count", instructions="Mine.")
        with self.assertRaisesRegex(ValueError, "conflicting feature key"):
            self.db.import_release(self.folder, cik=PG)
        self.assertEqual(self.db.list_features(), (personal,))
        self.assertEqual(self.db.list_records(kind="Variable").records, ())

    def test_business_mix_retirement_and_return_across_an_unknown_reading(self):
        row = mix()
        self.base(row)
        unknown = row | {"date": "2026-03-31", "value": None, "available": None, "members": [], "evidence": []}
        returned = row | {"date": "2026-06-30", "members": [line | {"since": "2026-06-30"} for line in row["members"]]}
        fixture(self.folder, MIX, [row, unknown, returned])
        self.assertEqual(self.db.import_release(self.folder, cik=DISNEY)["added"], 12)
        self.assertEqual(self.db.import_release(self.folder, cik=DISNEY)["unchanged"], 12)
        with RecordStore(self.path, as_of="2025-12-31", read_only=True) as before:
            self.assertEqual({line.member: line.value for line in before.relationships(self.company)},
                             {line["member"]: line["value"] for line in row["members"]})
        with RecordStore(self.path, as_of="2026-03-31", read_only=True) as gap:
            self.assertEqual(gap.relationships(self.company), ())
        self.assertEqual(len(self.db.relationships(self.company)), 3)
        self.assertEqual(len(self.db.member_table(MIX).rows), 9)
        self.assertEqual([value["value"] for value in self.db.feature_values(MIX).values], [1, None, 1])
        self.db.export_layer(self.folder / "map.sqlite", version="1", base_layer="base")
        with RecordStore(self.folder / "reader.sqlite") as reader:
            reader.attach_layer(self.folder / "base.sqlite")
            reader.attach_layer(self.folder / "map.sqlite")
            self.assertEqual(reader.relationships(self.company), self.db.relationships(self.company))
            self.assertEqual(reader.feature_values(MIX).values[0]["published_issuer"]["tickers"], ["DIS"])
            for record in reader.list_records(kind="Variable").records:
                self.assertEqual(record.attributes["published_issuer"]["cik"], DISNEY)

    def test_missing_filing_and_ambiguous_issuer_are_reported_together(self):
        row = growth()
        self.base(row, duplicates=True)
        row["evidence"][0]["source"] += ".missing"
        fixture(self.folder, GROWTH, [row])
        with self.assertRaisesRegex(ValueError, "ambiguous Entity.*missing filing"):
            self.db.import_release(self.folder, cik=PG)
        self.assertEqual(self.db.list_features(), ())

    def test_non_ascii_offsets_must_match_the_actual_document(self):
        row = growth()
        row["evidence"][0].update(quote="€", start_byte=3, end_byte=6)
        self.base(row, text="€£X€")
        fixture(self.folder, GROWTH, [row])
        with self.assertRaisesRegex(ValueError, "quote mismatch"):
            self.db.import_release(self.folder, cik=PG)
        self.assertEqual(self.db.list_features(), ())
        row["evidence"][0].update(start_byte=None, end_byte=None)
        fixture(self.folder, GROWTH, [row])
        with self.assertRaisesRegex(ValueError, "quote occurs"):
            self.db.import_release(self.folder, cik=PG)
        row["evidence"][0].update(start_byte=6, end_byte=9)
        fixture(self.folder, GROWTH, [row])
        self.db.import_release(self.folder, cik=PG)
        self.assertEqual(self.db.feature_values(GROWTH).values[0]["evidence"][0]["start_byte"], 6)
