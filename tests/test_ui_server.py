from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from stated import LayerWriter, RecordStore
from stated.demo import prepare
from stated.ui.server import make_server, prepare_workspace


class ServerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = self.db_path = Path(directory.name) / "research.sqlite"
        with RecordStore(db_path) as db:  # The company is what a loader brings: always seen.
            self.entity = db.create("Entity", text="PowerFrame Inc. (PowerFrame)", author_id="a").id
        with RecordStore(db_path, as_of="2024-06-28") as db:  # A Finding and its links are written only at a cutoff.
            finding = db.create("Finding", text="Two customers were 22% and 14% of revenue.", author_id="a").id
            self.finding = finding
            db.create_link(finding, self.entity, "about", author_id="a")
            source = db.ingest_source(description="PowerFrame 10-K", document_text="Sales to one customer were 22%.",
                                      author_id="a", attributes={"published": "2024-01-02"}).id
            db.patch(finding, author_id="a", citations=[{"source_id": source, "quote": "one customer were 22%"}])
        self.server = make_server(db_path)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def call(self, method, path, body=None, headers=None, port=None):
        connection = HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        connection.request(method, path, None if body is None else json.dumps(body),
                           {"Content-Type": "application/json"} | (headers or {}))
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, (json.loads(data) if response.getheader("Content-Type") == "application/json" else data)

    def test_the_page_is_served_and_only_reads(self):
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/static/app.js", page)
        self.assertEqual(self.call("GET", "/static/app.js")[0], 200)
        self.assertEqual(self.call("GET", "/static/../server.py")[0], 404)
        # Started without an agent, the app shows what was asked before and takes no question.
        self.assertEqual(self.call("GET", "/api/threads"), (200, []))
        self.assertEqual(self.call("POST", "/api/threads", {"question": "Why?"}),
                         (400, {"error": "this app was started without an agent to answer questions"}))
        self.assertEqual(self.call("PUT", "/api/threads", {"question": "Why?"})[0], 501)

    def test_risk_reports_require_a_local_run_and_valid_forecast_selection(self):
        api = "/api/risk"
        self.assertEqual(self.call("GET", api), (200, []))
        root = self.db_path.with_name(self.db_path.name + ".risk")
        self.assertFalse(root.exists())
        identity = "a" * 32
        folder = root / identity
        folder.mkdir(parents=True)
        summary = {"id": identity, "created": "today", "dates": ["2025-01-06"]}
        (folder / "summary.json").write_text(json.dumps(summary))
        (folder / "2025-01-06-21.json").write_text("{}")
        (folder / "2025-01-06-1.json").symlink_to(folder / "summary.json")
        (root / ("b" * 32)).symlink_to(folder, target_is_directory=True)
        self.assertEqual(self.call("GET", api), (200, [summary]))
        trial = api + "?trial=" + identity + "&date=2025-01-06&horizon="
        self.assertEqual(self.call("GET", trial + "21"), (200, {}))
        self.assertEqual(self.call("GET", trial + "1")[0], 404)
        self.assertEqual(self.call("GET", trial + "3")[0], 400)
        self.assertEqual(self.call("GET", api + "?trial=..%2F")[0], 400)
        self.assertEqual(self.call("GET", api + "?trial=" + "b" * 32)[0], 404)

    def test_factor_view_reads_only_local_trial_files(self):
        api = "/api/factors"
        root = self.db_path.with_name(self.db_path.name + ".factors")
        before = self.db_path.read_bytes()
        self.assertEqual(self.call("GET", api), (200, []))
        self.assertFalse(root.exists())
        first, failed = "a" * 32, "b" * 32
        for identity in (first, failed):
            folder = root / identity
            folder.mkdir(parents=True)
            (folder / "trial.json").write_text(json.dumps({"id": identity, "created": identity}))
        (root / first / "diagnostics.json").write_text('[{"decision_date": "2025-06-02"}]')
        (root / first / "exposures.csv").write_text("return_date,security_id\n2025-06-03,A\n2025-06-04,B\n")
        self.assertEqual([row["id"] for row in self.call("GET", api)[1]], [failed, first])
        self.assertEqual(self.call("GET", api + "?trial=" + failed), (200, []))
        trial = api + "?trial=" + first
        self.assertEqual(self.call("GET", trial), (200, [{"decision_date": "2025-06-02"}]))
        self.assertEqual(self.call("GET", trial + "&date=2025-06-03"),
                         (200, [{"return_date": "2025-06-03", "security_id": "A"}]))
        self.assertEqual(self.call("GET", trial + "&date=invalid")[0], 400)
        self.assertEqual(self.call("GET", api + "?trial=..%2F")[0], 400)
        self.assertEqual(self.call("GET", api + "?trial=" + "c" * 32)[0], 404)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_map_uses_only_the_latest_visible_ticker_label_and_preserves_ambiguity(self):
        with RecordStore(self.db_path) as store:
            other = store.create("Entity", text="Second company", author_id="loader").id
            for day, company, ticker in [("2023-01-01", self.entity, "ONE"), ("2024-01-01", other, "ONE"),
                                         ("2025-01-01", self.entity, "TWO")]:
                report = store.ingest_source(description="Report", document_text=day, author_id="loader",
                                             attributes={"published": day, "tickers": [ticker]})
                with RecordStore(self.db_path, as_of=day) as dated:
                    dated.create_link(report.id, company, "about", author_id="loader")
        for year, tickers, expected in [(2022, "ONE", set()), (2023, "one", {self.entity}),
                                        (2024, "ONE", {self.entity, other}), (2025, "ONE", {other}),
                                        (2024, "TWO", set()), (2025, "TWO", {self.entity})]:
            status, data = self.call("GET", f"/api/map?date={year}-06-01&q={tickers}")
            self.assertEqual(status, 200)
            self.assertEqual({item["id"] for item in data["matches"]}, expected)
        self.assertEqual(self.call("GET", "/api/map?id=" + self.entity)[0], 400)
        self.assertEqual(self.call("GET", "/api/map?date=2025-13-01&q=ONE")[0], 400)

    def test_browse_demo_at_two_dates_follow_a_customer_and_verify_its_source(self):
        path = prepare(self.db_path.parent / "sample")
        before = path.read_bytes()
        server = make_server(path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def browse(params, day="2026-07-09"):
            status, data = self.call("GET", f"/api/map?date={day}&{params}", port=server.server_address[1])
            self.assertEqual(status, 200)
            return data

        subject, = browse("q=Skyworks")["matches"]
        example, = browse("")["examples"]
        self.assertEqual((example["id"], example["date"]), (subject["id"], "2026-07-09"))
        self.assertEqual(browse("", "2026-07-08")["examples"], [])
        self.assertNotIn("examples", browse("q=Apple"))
        for query in ("SWKS", "0000004127", "4127"):
            self.assertEqual(browse("q=" + query)["matches"][0]["id"], subject["id"])
        self.assertEqual(browse("id=" + subject["id"], "2025-10-27")["relationships"], [])
        self.assertEqual(browse("id=" + subject["id"], "2025-11-06")["excerpts"], [])
        found = browse("id=" + subject["id"])
        products, = found["excerpts"]
        self.assertEqual(products["source"], "783e84fe-539b-5003-a7a4-6f6e9c58bd2e")
        self.assertEqual(products["form"], "10-K")
        self.assertEqual(products["published"], "2025-11-07T21:08:12Z")
        self.assertIn("analog and mixed-signal semiconductor products", products["quote"])
        self.assertNotIn("%", products["quote"])
        self.assertEqual(browse("id=" + subject["id"], "2025-11-07")["excerpts"], [products])
        with RecordStore(path, as_of=found["date"], read_only=True) as reader:
            self.assertEqual(reader.read_source_text(products["source"]), products["quote"])
            source = reader.read(products["source"])
            self.assertEqual(source.attributes["url"], products["url"])
            self.assertEqual(source.attributes["original_start_byte"], 12390)
            self.assertEqual(source.attributes["original_end_byte"], 12815)
            standing = reader.relationships(subject["id"])
            self.assertEqual([item["id"] for item in found["relationships"]], [record.id for record in standing])
        customer, = [item for item in found["relationships"] if item["kind"] == "customer"]
        self.assertEqual(customer["value"], 0.67)
        self.assertEqual(customer["disclosure"], {"period": "FY2025", "named": True,
                                                  "channels": ["direct", "distributors", "contract manufacturers"]})
        deal, = [item for item in found["relationships"] if item["kind"] == "acquisition_target"]
        self.assertEqual(deal["disclosure"], {"status": "proposed", "announced": "2025-10-28",
                                             "cash_usd_per_share": 32.5, "currency": "USD", "shares_per_share": 0.96})
        self.assertEqual(browse("id=" + deal["other_id"])["relationships"], [deal])
        announcement, = browse("id=" + subject["id"], "2025-10-28")["relationships"]
        self.assertEqual(announcement["disclosure"], deal["disclosure"])
        self.assertEqual(announcement["as_of"], "2025-10-28")
        self.assertNotIn("June", announcement["text"])
        quote, = customer["citations"]
        self.assertIn("67%", quote["quote"])
        self.assertEqual((quote["form"], quote["published"]), ("10-K", "2025-11-07T21:08:12Z"))
        self.assertTrue(quote["url"].startswith("https://www.sec.gov/Archives/"))
        self.assertEqual(browse("id=" + customer["other_id"])["relationships"], [customer])
        self.assertEqual(browse("id=" + customer["other_id"])["excerpts"], [])
        self.assertEqual(path.read_bytes(), before)

    def test_a_question_is_answered_in_the_background_by_one_session(self):
        release = threading.Event()

        class Harness:
            name, calls = "fake", []

            def run(self, prompt, *, cwd, env=None, timeout=None, writable=()):
                self.calls.append(env)
                release.wait(5)
                return json.dumps({"title": "Two customers were 36% of revenue.", "body": "The filing says so. [1]",
                                   "sources": [{"record": finding}]})

        finding, server = self.finding, make_server(self.db_path, harness=Harness())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        ask = lambda path, body, **headers: self.call("POST", path, body, headers, port=port)
        # Only this app's own page asks, and only with a question that can be asked.
        asked = {"question": "How concentrated are sales?", "as_of": "2024-06-28", "effort": 1}
        self.assertEqual(ask("/api/threads", asked, Origin="https://example.com")[0], 403)
        self.assertEqual(ask("/api/threads", asked, **{"Content-Type": "text/plain"})[0], 415)
        for body, message in ((asked | {"effort": 20}, "effort must be one of 1, 5"), (asked | {"question": " "}, "nonblank"),
                              (asked | {"as_of": "June"}, "as_of must be a date")):
            status, result = ask("/api/threads", body)
            self.assertEqual(status, 400)
            self.assertIn(message, result["error"])
        self.assertEqual(ask("/api/threads/missing/turns", asked)[0], 404)
        self.assertEqual(self.call("GET", "/api/threads", port=port), (200, []))  # None of those left a thread.

        status, thread = ask("/api/threads", asked, Origin=f"http://127.0.0.1:{port}")
        self.assertEqual((status, thread["title"], [(t["status"], t["as_of"], t["effort"]) for t in thread["turns"]]),
                         (201, "How concentrated are sales?", [("running", "2024-06-28", 1)]))
        status, result = ask(f"/api/threads/{thread['id']}/turns", {"question": "And the year before?"})
        self.assertEqual((status, result["error"]), (400, "this thread's last question is still being answered"))
        def settled():
            for _ in range(100):
                found = self.call("GET", f"/api/threads/{thread['id']}", port=port)[1]
                if all(turn["status"] != "running" for turn in found["turns"]):
                    return found
                time.sleep(0.05)

        release.set()
        (turn,) = settled()["turns"]
        self.assertEqual((turn["status"], turn["error"], turn["answer"]["sources"][0]["record"]), ("done", None, self.finding))
        self.assertEqual((Harness.calls[0]["STATED_READ_ONLY"], Harness.calls[0]["STATED_AS_OF"]), ("1", "2024-06-28"))
        status, thread = ask(f"/api/threads/{thread['id']}/turns", {"question": "And the year before?"})
        self.assertEqual((status, [t["effort"] for t in thread["turns"]]), (201, [1, 5]))  # Five minutes unless told.
        self.assertEqual([t["status"] for t in settled()["turns"]], ["done", "done"])
        self.assertEqual(self.call("GET", "/api/status", port=port)[1]["ask"],
                         {"harness": "fake", "efforts": [1, 5], "default_effort": 5, "service": None})
        self.assertEqual(self.call("GET", "/api/threads/missing", port=port)[0], 404)

    def test_a_record_is_served_with_its_citations_and_connections(self):
        status, record = self.call("GET", f"/api/records/{self.finding[:8]}")
        self.assertEqual((status, record["id"], record["kind"], record["layer"]), (200, self.finding, "Finding", "workspace"))
        # The source is seen from its publication date; the Finding is seen from its stamp.
        self.assertEqual(record["citations"], [{"quote": "one customer were 22%", "source": record["citations"][0]["source"],
                                                "title": "PowerFrame 10-K", "seen_from": "2024-01-02"}])
        self.assertEqual(record["seen_from"], record["as_of"])
        self.assertEqual([(c["relation"], c["direction"], c["record"]["kind"]) for c in record["connections"]],
                         [("about", "out", "Entity"), ("supported_by", "out", "Source")])
        self.assertEqual(record["connections"][0]["record"], {"id": self.entity, "kind": "Entity",
                                                              "text": "PowerFrame Inc. (PowerFrame)", "seen_from": ""})
        self.assertEqual(record["connections"][1]["record"]["seen_from"], "2024-01-02")
        self.assertNotIn("citations", record["attributes"])
        status, entity = self.call("GET", f"/api/records/{self.entity}")
        self.assertEqual((entity["connections"][0]["direction"], entity["connections"][0]["record"]["id"]), ("in", self.finding))
        self.assertEqual(self.call("GET", "/api/records/missing")[0], 404)

    def test_features_are_grouped_by_where_the_readings_live(self):
        from stated.ui.server import App
        path = prepare(self.db_path.parent / "sample")
        app = App(path)
        published = app.features()
        self.assertTrue(published and all(f["published"] for f in published))
        shared = published[0]["definition"]
        with RecordStore(path) as db:
            db.define_feature(author_id=shared["author_id"], key="local", type="boolean", instructions="Disclosed?")
        self.assertEqual([f["definition"]["key"] for f in app.features() if not f["published"]], ["local"])
        with RecordStore(path, as_of="2026-10-01") as db:
            company = db.create("Entity", text="New company", author_id="a")
            db.contribute(author_id="a", records=[{"ref": "v", "kind": "Variable", "text": "Unknown.",
                "attributes": {"key": shared["key"], "feature": shared["id"], "value": None}}],
                links=[{"from_id": "v", "to_id": company.id, "relation": "about"}])
        self.assertEqual({f["definition"]["key"] for f in app.features() if not f["published"]}, {"local", shared["key"]})

    def test_features_are_served_with_their_subjects_and_series(self):
        with RecordStore(self.db_path) as db:
            share = db.define_feature(author_id="r", key="top_customer", type="number", instructions="Top customer share.")
        with RecordStore(self.db_path, as_of="2024-02-01") as db:
            value = db.contribute(author_id="agent", records=[{"ref": "v", "kind": "Variable", "text": "22% of sales.",
                "attributes": {"key": "top_customer", "feature": share.id, "value": 0.22}}],
                links=[{"from_id": "v", "to_id": self.entity, "relation": "about"}]).records["v"]
        status, features = self.call("GET", "/api/features")
        self.assertFalse(features[0]["published"])
        self.assertEqual((status, [(f["definition"]["key"], f["subjects"], f["latest"]) for f in features]),
                         (200, [("top_customer", 1, "2024-02-01")]))
        status, feature = self.call("GET", "/api/features/top_customer")
        self.assertEqual((status, feature["definition"]["id"], feature["due"], feature["in_sample"]), (200, share.id, None, 1))
        self.assertEqual(feature["subjects"], [{"subject_id": self.entity, "subject": "PowerFrame Inc. (PowerFrame)",
            "value_id": value.id, "value": 0.22, "as_of": "2024-02-01", "checked": "2024-02-01", "values": 1}])
        status, series = self.call("GET", f"/api/features/{share.id[:8]}/subjects/{self.entity[:8]}")
        self.assertEqual((status, series["checks"], series["points"]), (200, [], [{"id": value.id, "as_of": "2024-02-01",
            "value": 0.22, "author_id": "agent", "in_sample": True}]))
        self.assertEqual(self.call("GET", "/api/features/missing")[0], 404)
        self.assertEqual(self.call("GET", f"/api/features/top_customer/subjects/{self.finding}")[0], 400)
        self.assertEqual(self.call("GET", "/api/features/top_customer/values")[0], 404)

        with RecordStore(self.db_path, as_of="2024-03-01") as db:
            db.confirm_value(value.id, author_id="agent")
        status, review = self.call("GET", "/api/features/top_customer/readings")
        self.assertEqual(status, 200)
        self.assertFalse(review["scoped"])
        self.assertEqual(review["dates"], ["2024-02-01", "2024-03-01"])
        self.assertEqual(review["rows"][0]["cells"]["2024-03-01"], [0.22, value.id, "2024-02-01"])
        from stated.ui.review import readings
        with RecordStore(self.db_path, as_of="2024-02-15", read_only=True) as db:
            self.assertEqual(readings(db, share.id)["dates"], ["2024-02-01"])

    def test_a_set_s_series_carries_the_members_standing(self):
        with RecordStore(self.db_path) as db:
            mix = db.define_feature(author_id="r", key="business_mix", type="number", min=0, max=1,
                                    categories=["hardware", "services"], instructions="Revenue by line.")
        with RecordStore(self.db_path, as_of="2024-02-01") as db:
            member = db.contribute(author_id="agent", records=[
                {"ref": "m", "kind": "Variable", "text": "Hardware is 80% of sales.", "attributes": {
                    "set": mix.id, "kind": "business_mix", "key": "business_mix:hardware", "member": "hardware", "value": 0.8}},
                {"ref": "v", "kind": "Variable", "text": "One line disclosed.", "attributes": {
                    "key": "business_mix", "feature": mix.id, "value": 0.8}}],
                links=[{"from_id": "m", "to_id": self.entity, "relation": "about"},
                       {"from_id": "v", "to_id": self.entity, "relation": "about"}]).records["m"]
        status, series = self.call("GET", f"/api/features/business_mix/subjects/{self.entity}")
        self.assertEqual((status, [(m["id"], m["member"], m["value"], m["as_of"]) for m in series["members"]]),
                         (200, [(member.id, "hardware", 0.8, "2024-02-01")]))

        def overview():
            status, data = self.call("GET", "/api/features/business_mix")
            self.assertEqual(status, 200)
            row, = data["subjects"]
            return row["checked"], row["breakdown"]

        self.assertEqual(overview(), ("2024-02-01", {"hardware": 0.8}))
        with RecordStore(self.db_path, as_of="2024-03-01") as db:
            head = db.feature_subjects(mix.id).subjects[0].value_id
            service = db.contribute(author_id="agent", records=[
                {"ref": "m", "kind": "Variable", "text": "Services are 20%.", "attributes": {
                    "set": mix.id, "kind": "business_mix", "key": "business_mix:services",
                    "member": "services", "value": 0.2}}],
                links=[{"from_id": "m", "to_id": self.entity, "relation": "about"}]).records["m"]
            updated = db.patch(head, author_id="agent", attributes={"value": 1.0})
        self.assertEqual(overview(), ("2024-03-01", {"hardware": 0.8, "services": 0.2}))
        with RecordStore(self.db_path, as_of="2024-04-01") as db:
            db.patch(service.id, author_id="agent", attributes={"retired": True})
            db.patch(updated.id, author_id="agent", attributes={"value": 0.8})
        with RecordStore(self.db_path, as_of="2024-05-01") as db:
            db.patch(member.id, author_id="agent", attributes={"value": 0.7})
        # A line written after the latest completed reading does not change that reading.
        self.assertEqual(overview(), ("2024-04-01", {"hardware": 0.8}))

    def test_status_describes_the_workspace(self):
        status, result = self.call("GET", "/api/status")
        self.assertEqual((status, sorted(result)), (200, ["ask", "database", "layers", "review", "workspace"]))
        self.assertIsNone(result["review"])
        self.assertEqual(result["ask"], {"harness": None, "efforts": [1, 5], "default_effort": 5, "service": None})
        self.assertEqual([(layer["name"], layer["writable"]) for layer in result["layers"]], [("workspace", True)])
        self.assertTrue(result["database"].endswith("research.sqlite"))

    def test_first_run_creates_the_database_and_attaches_a_base(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with RecordStore(folder / "publisher.sqlite", layer="base") as db:
                db.create("Entity", text="PowerFrame", author_id="a")
                db.export_layer(folder / "base.sqlite", version="2026.10.01")
            db_path, notes = prepare_workspace(folder / "fund" / "research.sqlite")
            self.assertTrue(db_path.is_file())
            self.assertEqual(len(notes), 2)
            self.assertIn("Created your research folder", notes[0])
            self.assertIn("No base layer yet", notes[1])
            db_path, notes = prepare_workspace(db_path, base=folder / "base.sqlite")
            self.assertIn("Attached the base layer, version 2026.10.01", notes[0])
            with RecordStore(db_path) as db:
                self.assertEqual([(l.name, l.version, l.writable) for l in db.layers()],
                                 [("fund", "", True), ("base", "2026.10.01", False)])
            # A base.sqlite beside a new database is attached without being named.
            (folder / "other").mkdir()
            shutil.copyfile(folder / "base.sqlite", folder / "other" / "base.sqlite")
            db_path, notes = prepare_workspace(folder / "other" / "research.sqlite")
            self.assertIn("Attached the base layer", notes[1])
            self.assertEqual(prepare_workspace(db_path)[1], [])  # Nothing to do the second time.

    def test_a_base_made_to_be_the_database_becomes_it(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)

            def base(name):
                writer = LayerWriter(folder / name, name="base", version="2026.11.24", author_id="builder", keyword_index=False)
                writer.entity("11111111-1111-5111-8111-111111111111", "PowerFrame", {"cik": "0000000001"})
                writer.seal()
                return folder / name

            db_path, notes = prepare_workspace(folder / "fund" / "research.sqlite", base=base("download.sqlite"))
            self.assertFalse((folder / "download.sqlite").exists())  # Moved into place, not copied.
            self.assertEqual(len(notes), 2)
            self.assertIn("download.sqlite is now", notes[0])
            self.assertIn("on the base layer, version 2026.11.24", notes[1])
            with RecordStore(db_path) as db:
                self.assertEqual([(l.name, l.version, l.writable) for l in db.layers()],
                                 [("fund", "", True), ("base", "2026.11.24", False)])
                self.assertEqual(db.create("Entity", text="Mine", author_id="a").layer, "fund")
            self.assertEqual(prepare_workspace(db_path)[1], [])
            # An existing research folder is not replaced, and the file is left where it was.
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare_workspace(db_path, base=base("again.sqlite"))
            self.assertTrue((folder / "again.sqlite").is_file())
            self.assertEqual(sorted(path.name for path in folder.glob("*.sqlite*")), ["again.sqlite"])  # Nothing left beside it.
            # Put in place by hand, it is given the user's layer; left beside a database, it is not attached.
            (folder / "byhand").mkdir()
            shutil.move(base("third.sqlite"), folder / "byhand" / "research.sqlite")
            self.assertIn("on the base layer", prepare_workspace(folder / "byhand" / "research.sqlite")[1][0])
            (folder / "beside").mkdir()
            shutil.move(base("fourth.sqlite"), folder / "beside" / "base.sqlite")
            self.assertIn("No base layer yet", prepare_workspace(folder / "beside" / "research.sqlite")[1][1])



if __name__ == "__main__":
    unittest.main()
