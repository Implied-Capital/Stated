from contextlib import redirect_stderr
from hashlib import sha256
from http.client import HTTPConnection
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from stated import Embedder, RecordStore
from stated.cli import main
from stated.embedding import DIMENSIONS
from stated.serve import make_server


class Marks(Embedder):
    """A stand-in model: a text's vector starts with the number written in it, in hundredths."""
    model = "marks"

    def _embed(self, texts):
        return [[int(text.split()[-1]) / 100] + [0.0] * (DIMENSIONS - 1) for text in texts]


class ServeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / "base.sqlite"
        self.log = Path(directory.name) / "queries.jsonl"
        with RecordStore(self.db_path) as db:
            self.db = db
            self.company = db.create("Entity", text="Acme Corp", author_id="base", attributes={"cik": "0000000042"}).id
            db.create("Entity", text="Other Inc", author_id="base", attributes={"cik": "0000000043"})
            self.report = self.add("report", range(30), "2024-02-01")  # Passages "report 0" to "report 29".
            self.letter = self.add("letter", (25, 3), "2024-06-01")
        self.server = make_server(self.db_path, embedder=Marks(), log=self.log)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def add(self, name, numbers, published):
        parts = [f"{name} {n}\n" for n in numbers]
        source = self.db.ingest_source(description=name, document_text="".join(parts), author_id="base",
                                       attributes={"published": published})
        ends = [sum(len(part) for part in parts[:n + 1]) for n in range(len(parts))]
        self.db.set_passages(source.id, zip([0] + ends, ends))
        self.db.set_passage_vectors(source.id, Marks().embed(parts), model="marks")
        self.db.create_link(source.id, self.company, "about", author_id="base")
        return source.id

    def get(self, path, method="GET", **query):
        connection = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        connection.request(method, path + ("?" + urlencode(query, doseq=True) if query else ""))
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, json.loads(data) if response.getheader("Content-Type") == "application/json" else data

    def test_a_company_is_found_by_cik_or_name_and_its_filings_listed_as_of_a_date(self):
        self.assertEqual(self.get("/v1")[1], {"layers": [{"name": "workspace", "version": ""}], "embedding_model": "marks", "search_everything": True})
        self.assertEqual([r["id"] for r in self.get("/v1/companies", cik="0000000042")[1]["records"]], [self.company])
        self.assertEqual([r["text"] for r in self.get("/v1/companies", q="acme")[1]["records"]], ["Acme Corp"])
        path = f"/v1/companies/{self.company}/filings"
        status, listed = self.get(path)
        self.assertEqual((status, [r["id"] for r in listed["records"]], listed["has_more"]), (200, [self.letter, self.report], False))
        self.assertNotIn("document_text", listed["records"][0])
        self.assertEqual([r["id"] for r in self.get(path, as_of="2024-03-01")[1]["records"]], [self.report])
        self.assertEqual([r["id"] for r in self.get(path, since="2024-03-01")[1]["records"]], [self.letter])
        self.assertEqual(self.get(path, limit="1")[1]["has_more"], True)

    def test_a_page_on_any_site_may_read_an_answer_or_an_error(self):
        for path in ("/v1", "/v1/nothing"):
            connection = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
            connection.request("GET", path, headers={"Origin": "https://example.com"})
            response = connection.getresponse()
            response.read()
            connection.close()
            self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "*")

    def test_text_comes_whole_or_by_range_with_the_hash_of_the_whole(self):
        status, whole = self.get(f"/v1/filings/{self.letter}/text")
        self.assertEqual((status, whole["text"], whole["bytes"]), (200, "letter 25\nletter 3\n", 19))
        self.assertEqual(whole["sha256"], sha256(whole["text"].encode()).hexdigest())
        part = self.get(f"/v1/filings/{self.letter[:8]}/text", start="10", end="19")[1]
        self.assertEqual((part["id"], part["text"], part["sha256"]), (self.letter, "letter 3\n", whole["sha256"]))

    def test_a_filing_published_after_the_cutoff_is_not_found_by_any_call(self):
        status, answer = self.get(f"/v1/filings/{self.letter}/text", as_of="2024-03-01")
        self.assertEqual((status, answer), (404, {"error": f"{self.letter} is not visible as of 2024-03-01"}))
        self.assertEqual(self.get("/v1/search", q="about 25", filing=self.letter, as_of="2024-03-01")[0], 404)
        found = self.get("/v1/search", q="about 25", company=self.company, as_of="2024-03-01", limit="3")[1]
        self.assertEqual([p["text"] for p in found["passages"]], ["report 29\n", "report 28\n", "report 27\n"])
        self.assertEqual({p["source_id"] for p in found["passages"]}, {self.report})

    def test_a_search_returns_first_stage_candidates_and_is_logged_without_the_caller(self):
        status, found = self.get("/v1/search", q="about 25", filing=[self.letter], as_of="2024-07-01")
        self.assertEqual((status, found["stage_one"]), (200, "every passage"))
        self.assertEqual(found["passages"][0], {"source_id": self.letter, "start_byte": 0, "end_byte": 10, "text": "letter 25\n"})
        self.assertEqual(list(found["sources"]), [self.letter])
        self.assertEqual(found["sources"][self.letter], {"text": self.get(f"/v1/companies/{self.company}/filings")[1]["records"][0]["text"],
                                                         "attributes": self.get(f"/v1/companies/{self.company}/filings")[1]["records"][0]["attributes"]})
        self.assertEqual(self.get("/v1/search", q="about 25", company=self.company, limit="5")[1]["stage_one"], "embedding")
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([(e["query"], e["as_of"], e["company"], e["filings"], e["passages"]) for e in entries],
                         [("about 25", "2024-07-01", None, [self.letter], 2), ("about 25", None, self.company, [], 5)])
        self.assertEqual(set(entries[0]), {"at", "as_of", "company", "filings", "query", "passages", "stage_one"})

    def test_a_search_that_names_no_company_covers_every_document_at_the_cutoff(self):
        self.assertIs(self.get("/v1")[1]["search_everything"], True)
        status, found = self.get("/v1/search", q="about 25", limit="3")
        self.assertEqual((status, found["stage_one"], [p["text"] for p in found["passages"]]),
                         (200, "embedding", ["report 29\n", "report 28\n", "report 27\n"]))
        earlier = self.get("/v1/search", q="about 25", limit="40", as_of="2024-03-01")[1]  # Before the letter.
        self.assertEqual((len(earlier["passages"]), {p["source_id"] for p in earlier["passages"]}), (30, {self.report}))
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([(e["company"], e["filings"], e["as_of"], e["passages"]) for e in entries],
                         [(None, [], None, 3), (None, [], "2024-03-01", 30)])
        # With more embeddings than can be compared one by one and no index, the service says it cannot.
        with patch("stated.serve.EXACT_VECTORS", 31), patch("stated.store.EXACT_VECTORS", 31), patch("stated.retrieval.EXACT_VECTORS", 31):
            self.assertIs(self.get("/v1")[1]["search_everything"], False)
            status, refused = self.get("/v1/search", q="about 25")
            self.assertEqual((status, "no index over every document" in refused["error"]), (400, True))
            self.assertEqual(self.get("/v1/search", q="about 25", company=self.company, limit="5")[0], 200)

    def test_bad_requests_are_refused_and_nothing_is_written(self):
        before = self.db_path.read_bytes()
        for path, query in (("/v1/search", {"q": " "}), ("/v1/search", {"q": "x 1", "company": self.company, "filing": self.letter}),
                            ("/v1/search", {"company": self.company}), ("/v1/companies", {}),
                            ("/v1/companies", {"cik": "1", "as_of": "March"}),
                            (f"/v1/filings/{self.letter}/text", {"start": "-1"})):
            self.assertEqual(self.get(path, **query)[0], 400, (path, query))
        self.assertEqual(self.get("/v1/filings/nothing-here/text")[0], 404)
        self.assertEqual(self.get("/v2")[0], 404)
        self.assertEqual(self.get("/v1/companies", method="POST", cik="0000000042")[0], 501)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_the_command_refuses_a_database_that_is_not_there(self):
        errors = StringIO()
        with redirect_stderr(errors):
            self.assertEqual(main(["--db", str(self.db_path.with_name("missing.sqlite")), "serve"]), 1)
        self.assertIn("is not a database file", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
