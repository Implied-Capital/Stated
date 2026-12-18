"""A read-only HTTP service over a database of published documents, such as the base layer: the reads an agent
session makes of documents it did not write, for a research folder that does not hold them.

    GET /v1                                       the layers served, their versions, the embedding model, and
                                                  whether a search may name no company (search_everything)
    GET /v1/companies?cik=0000320193 | ?q=NAME    Entities, by an exact CIK or by words of the name
    GET /v1/companies/ID/filings?since=DATE       the Sources about one, newest first, without their text
    GET /v1/filings/ID/text?start=N&end=N         a Source's text or a byte range of it, with the whole text's hash
    GET /v1/search?q=QUESTION&company=ID          the passages nearest a question, inside one company's
                                                  documents, inside named ones (&filing=ID, repeated), or
                                                  with neither among every document, which a large database
                                                  answers through its index (`stated index-vectors`);
                                                  with &between=N, also the passages lying between hits
                                                  fewer than N apart, which cutting excerpts needs
                                                  the answer's `sources` gives each document found: its
                                                  label and attributes, such as company, form and date

Every call takes `as_of`, a date, and answers as a reader on that date would be answered: the store applies the
cutoff, so a filing published later is not found, by any call. Nothing is written to the database. A search
returns the candidates of the first stage only, the way `retrieval.candidates` chooses them; scoring them and
cutting excerpts stays with the caller. Each search is written to the query log when one is named: when it was
made, its cutoff, its scope, the question and how many passages came back, and nothing about who asked.
"""

from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import parse_qs, unquote, urlparse

from ..retrieval.embedding import Embedder, embedder_from_environment
from ..retrieval import candidates
from ..storage.store import EXACT_VECTORS, RecordStore
from ..retrieval.vector_index import open_index


class Library:
    """The reads the service answers, each at a cutoff. One store is opened for each call."""

    def __init__(self, db_path: str | Path, *, embedder: Embedder | None = None, log: str | Path | None = None):
        self.db_path = Path(db_path).resolve()
        if not self.db_path.is_file():
            raise ValueError(f"{self.db_path} is not a database file")
        with RecordStore(self.db_path):  # Refuse a file this version cannot read before taking any request.
            pass
        self.embedder = embedder
        self.log = None if log is None else Path(log)
        self._writing = threading.Lock()

    def _searches_everything(self, db: RecordStore) -> bool:
        """Whether a search that names no company finds passages by meaning here: there is an index over every
        embedding, or few enough of them to compare one by one."""
        return self.embedder is not None and (open_index(self.db_path) is not None or db.vectors_within(EXACT_VECTORS))

    def about(self) -> dict:
        with RecordStore(self.db_path) as db:
            return {"layers": [{"name": l.name, "version": l.version} for l in db.layers()],
                    "embedding_model": db.vector_model(), "search_everything": self._searches_everything(db)}

    def companies(self, *, as_of: str | None, cik: str | None = None, q: str | None = None) -> dict:
        if (cik is None) == (q is None):
            raise ValueError("give cik or q, one of them")
        with RecordStore(self.db_path, as_of=as_of) as db:
            found = (db.list_records(kind="Entity", where={"cik": cik}).records if cik is not None
                     else db.search_records(q, kind="Entity"))
            return {"records": [asdict(record) for record in found]}

    def filings(self, company: str, *, as_of: str | None, since: str | None = None, limit: int = 100) -> dict:
        with RecordStore(self.db_path, as_of=as_of) as db:
            page = db.sources_about(company, since=since, limit=limit)
            return {"records": [asdict(record) for record in page.records], "has_more": page.has_more}

    def text(self, filing: str, *, as_of: str | None, start: int = 0, end: int | None = None) -> dict:
        with RecordStore(self.db_path, as_of=as_of) as db:
            source_id = db.resolve_id(filing)
            text = db.read_source_text(source_id, start_byte=start, end_byte=end)
            sha256, size = db.source_fingerprint(source_id)
            return {"id": source_id, "start_byte": start, "end_byte": size if end is None else end, "text": text,
                    "bytes": size, "sha256": sha256}

    def search(self, query: str, *, as_of: str | None, company: str | None = None, filings: tuple[str, ...] = (),
               limit: int = 50, between: int | None = None) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("q must be a question")
        if company is not None and filings:
            raise ValueError("search inside one company's documents (company) or named ones (filing), not both")
        with RecordStore(self.db_path, as_of=as_of) as db:
            if company is None and not filings:
                if not self._searches_everything(db):
                    raise ValueError("this service has no index over every document: search inside one company's "
                                     "documents (company) or named ones (filing)")
                source_ids = None
            else:
                source_ids = db.source_ids_about(company) if company is not None else tuple(db.resolve_id(f) for f in filings)
            found, stage_one = candidates(db, query, source_ids=source_ids, embedder=self.embedder, limit=limit)
            intervening = () if between is None else db._rse_intervening_passages(found, between)
            sources = {}
            for source_id in dict.fromkeys(segment.source_id for segment in found):
                record = db.read(source_id)
                sources[source_id] = {"text": record.text, "attributes": record.attributes}
        self._record({"at": datetime.now(UTC).isoformat(timespec="seconds"), "as_of": as_of, "company": company,
                      "filings": list(filings), "query": query, "passages": len(found), "stage_one": stage_one})
        plain = lambda segments: [{"source_id": s.source_id, "start_byte": s.start_byte, "end_byte": s.end_byte,
                                   "text": s.text} for s in segments]
        return {"stage_one": stage_one, "passages": plain(found), "intervening": plain(intervening), "sources": sources}

    def _record(self, entry: dict) -> None:
        if self.log is not None:
            with self._writing, self.log.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _whole(value: str | None, name: str) -> int | None:
    if value is None:
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"{name} must be a whole number")
    return int(value)


class Handler(BaseHTTPRequestHandler):
    def __init__(self, library: Library, *args, **kwargs):
        self.library = library
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):  # The query log is the record; requests are not printed.
        pass

    def do_GET(self):
        url = urlparse(self.path)
        parts = [unquote(part) for part in url.path.strip("/").split("/")]
        asked = parse_qs(url.query)
        one = lambda name: asked[name][-1] if name in asked else None
        as_of, library = one("as_of"), self.library
        try:
            if parts == ["v1"]:
                return self._json(library.about())
            if parts == ["v1", "companies"]:
                return self._json(library.companies(as_of=as_of, cik=one("cik"), q=one("q")))
            if len(parts) == 4 and parts[:2] == ["v1", "companies"] and parts[3] == "filings":
                return self._json(library.filings(parts[2], as_of=as_of, since=one("since"),
                                                  limit=_whole(one("limit"), "limit") or 100))
            if len(parts) == 4 and parts[:2] == ["v1", "filings"] and parts[3] == "text":
                return self._json(library.text(parts[2], as_of=as_of, start=_whole(one("start"), "start") or 0,
                                               end=_whole(one("end"), "end")))
            if parts == ["v1", "search"]:
                return self._json(library.search(one("q"), as_of=as_of, company=one("company"),
                                                 filings=tuple(asked.get("filing", ())),
                                                 limit=_whole(one("limit"), "limit") or 50,
                                                 between=_whole(one("between"), "between")))
        except KeyError as error:  # Unknown, or published after the cutoff: the message says which.
            return self._error(HTTPStatus.NOT_FOUND, str(error.args[0]) if error.args else "not found")
        except ValueError as error:
            return self._error(HTTPStatus.BAD_REQUEST, str(error))
        except RuntimeError as error:  # The embedding provider failed.
            return self._error(HTTPStatus.BAD_GATEWAY, str(error))
        self._error(HTTPStatus.NOT_FOUND, "not found")

    def _json(self, value, status=HTTPStatus.OK):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        # Every answer is public and read-only, so a page on any site may read it.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._json({"error": message}, status)


def make_server(db_path, *, host="127.0.0.1", port=0, embedder: Embedder | None = None, log=None) -> ThreadingHTTPServer:
    """A server over the database; port 0 picks a free one. Call serve_forever() to run it."""
    return ThreadingHTTPServer((host, port), partial(Handler, Library(db_path, embedder=embedder, log=log)))


def serve(db_path, *, host="127.0.0.1", port=8766, log=None) -> int:
    """Answer reads of the database until interrupted; returns the exit status. Searches are embedded with the
    key the environment holds, as a local search is."""
    server = make_server(db_path, host=host, port=port, embedder=embedder_from_environment(), log=log)
    print(f"Serving {Path(db_path).resolve()} at http://{host}:{server.server_address[1]}/v1"
          + (f", searches logged to {Path(log).resolve()}" if log is not None else ", searches not logged"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
