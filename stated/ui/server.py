"""Local app for browsing the map, inspecting features and asking questions. Graph access is read-only."""

from contextlib import closing
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import webbrowser
from urllib.parse import parse_qs, unquote, urlparse

from ..agents.harness import SKILLS, ClaudeCode, Codex, install_skills
from ..storage.store import RecordStore
from .threads import DEFAULT_EFFORT, EFFORTS, ThreadStore, check_turn, run_turn

STATIC = Path(__file__).with_name("static")
HARNESSES = {"claude-code": ClaudeCode, "codex": Codex}
_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


class App:
    """The state behind the handler: the workspace it reads, the app's own file of questions and answers,
    and the harness whose sessions answer. Without a harness the app shows answers and takes no question."""

    def __init__(self, db_path: str | Path, *, harness=None, review=None):
        self.db_path, self.harness = Path(db_path).resolve(), harness
        self.review = review
        if review:
            # A review can coexist with an active Ask session in the same workspace.
            self.store = self.harness = None
            return
        self.store = ThreadStore(self.db_path.with_name(self.db_path.stem + ".threads.sqlite"))
        self.store.fail_interrupted()  # A session does not outlive the app that started it.

    def status(self) -> dict:
        """What the page's foot and its Ask view show: the folder, the layers, and who answers. `service` is
        where a catalog layer's documents are read and searched, which logs the questions searched."""
        from ..catalog.hosted import service_address
        with RecordStore(self.db_path, read_only=True) as db:
            found = db.layers()
        layers = [{"name": l.name, "version": l.version, "writable": l.writable} for l in found]
        return {"workspace": str(self.db_path.parent), "database": str(self.db_path), "layers": layers,
                "review": self.review[0] if self.review else None,
                "ask": {"harness": getattr(self.harness, "name", None), "efforts": list(EFFORTS),
                        "default_effort": DEFAULT_EFFORT,
                        "service": service_address() if any(l.catalog for l in found) else None}}

    def ask(self, thread_id: str | None, question, effort, as_of) -> dict:
        """Start a question, in a new thread or as the next turn of one, and return the thread at once; one
        read-only session answers it in the background."""
        if self.harness is None:
            raise ValueError("this app was started without an agent to answer questions")
        effort = DEFAULT_EFFORT if effort is None else effort
        check_turn(question, effort, as_of)  # Before a thread is made for a question that cannot be asked.
        if thread_id is None:
            thread_id = self.store.create_thread(question, harness=self.harness.name)
        turn_id = self.store.start_turn(thread_id, question, effort=effort, as_of=as_of)
        threading.Thread(target=run_turn, args=(self.store, turn_id),
                         kwargs={"db_path": self.db_path, "harness": self.harness}, daemon=True).start()
        return self.store.thread(thread_id)

    def features(self) -> list:
        """The current feature definitions, each with how many subjects have a value and the latest value's date."""
        with RecordStore(self.db_path, read_only=True) as db:
            # Definitions are shared. Keep empty definitions and any feature extended locally in the workspace.
            published = {row[0] for row in db._db.execute("""
                SELECT json_extract(v.attributes, '$.feature') FROM records v JOIN layers USING (layer_key)
                WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') IS NOT NULL
                GROUP BY json_extract(v.attributes, '$.feature') HAVING max(writable) = 0""")}
            return [dict(asdict(c), published=c.definition.id in published) for c in db.feature_coverage()]

    def feature(self, feature: str) -> dict:
        """A feature definition by key or ID, with every subject's latest value and the dates still due."""
        with RecordStore(self.db_path, read_only=True) as db:
            found = db.feature_subjects(feature)
            result = asdict(found)
            if found.definition.type == "number" and found.definition.categories:
                from .review import breakdowns
                breakdowns(db, found.definition.id, result["subjects"])
            return result

    def feature_series(self, feature: str, subject_id: str) -> dict:
        """Every value of a feature about one subject in date order, and the dates it was confirmed."""
        with RecordStore(self.db_path, read_only=True) as db:
            return asdict(db.feature_series(feature, subject_id))

    def record(self, record_id: str) -> dict:
        """A record for the reader: its text and attributes, the passages it cites, and one hop of links."""
        with RecordStore(self.db_path, read_only=True) as db:
            record = db.read(db.resolve_id(record_id))
            citations = []
            for citation in record.attributes.get("citations") or []:
                if not isinstance(citation, dict):
                    continue
                quote = citation.get("quote")
                if not isinstance(quote, str):
                    try:
                        quote = db.read_source_text(citation.get("source_id"), start_byte=citation.get("start_byte"),
                                                    end_byte=citation.get("end_byte"))
                    except (KeyError, ValueError):
                        continue
                try:
                    source = db.read(citation["source_id"])
                    title = source.text.split(". ")[0][:120]
                except (KeyError, TypeError):
                    source = title = None
                citations.append({"quote": quote, "source": citation.get("source_id"), "title": title})
                if source and source.attributes.get("url"):
                    citations[-1].update(url=source.attributes["url"], title=source.text,
                                         published=source.attributes.get("published"))
            found = db.connections(record.id, limit=50)
            # When a cutoff first sees each record, so a feature value's evidence can be checked against its date.
            seen = db.seen_from([record.id, *found.records, *(c["source"] for c in citations if isinstance(c["source"], str))])
            for citation in citations:
                citation["seen_from"] = seen.get(citation["source"])
            connections = []
            for link in found.links:
                other = found.records[link.from_id if link.to_id == record.id else link.to_id]
                connections.append({"relation": link.relation, "direction": "in" if link.to_id == record.id else "out",
                                    "explanation": link.explanation, "record": {**_preview(other), "seen_from": seen.get(other.id)}})
        return {"id": record.id, "kind": record.kind, "text": record.text, "layer": record.layer,
                "author_id": record.author_id, "updated_at": record.updated_at, "as_of": record.as_of,
                "seen_from": seen.get(record.id),
                "attributes": {k: v for k, v in record.attributes.items() if k != "citations"},
                "citations": citations, "connections": connections, "has_more": found.has_more}


def _preview(record) -> dict:
    """What a linked record shows as a chip: its kind, the start of its text, and its status, key and value."""
    text = " ".join(record.text.split())
    keep = {k: record.attributes[k] for k in ("status", "basis", "key", "value") if k in record.attributes}
    return {"id": record.id, "kind": record.kind, "text": text if len(text) <= 200 else text[:199] + "…", **keep}


class Handler(BaseHTTPRequestHandler):
    def __init__(self, app: App, *args, **kwargs):
        self.app = app
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):  # Quiet by default; the terminal shows only the address.
        pass

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self._file("index.html")
        if path.startswith("/static/") and "/" not in path[8:] and ".." not in path:
            return self._file(path[8:])
        if path == "/api/status":
            return self._json(self.app.status())
        if path == "/api/risk":
            from .risk import reports
            params = parse_qs(urlparse(self.path).query)
            try:
                return self._json(reports(self.app.db_path, params.get("trial", [None])[0],
                                          params.get("date", [None])[0], params.get("horizon", [None])[0]))
            except (KeyError, FileNotFoundError):
                return self._error(HTTPStatus.NOT_FOUND, "No matching risk report.")
            except (ValueError, OSError, TypeError):
                return self._error(HTTPStatus.BAD_REQUEST, "Invalid risk report or selection.")
        if path == "/api/factors":
            from .factors import reports
            params = parse_qs(urlparse(self.path).query)
            try:
                return self._json(reports(self.app.db_path, params.get("trial", [None])[0],
                                          params.get("date", [None])[0]))
            except (KeyError, FileNotFoundError):
                return self._error(HTTPStatus.NOT_FOUND, "No matching factor report.")
            except (ValueError, OSError, TypeError):
                return self._error(HTTPStatus.BAD_REQUEST, "Invalid factor report or selection.")
        if path == "/api/map":
            from .map import browse
            params = parse_qs(urlparse(self.path).query)
            try:
                return self._json(browse(self.app.db_path, params.get("date", [""])[0],
                                         params.get("q", [""])[0], params.get("id", [""])[0]))
            except KeyError:
                return self._error(HTTPStatus.NOT_FOUND, "No such company at this date.")
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
        if path == "/api/features":
            return self._json(self.app.features())
        if path.startswith("/api/features/"):
            parts = [unquote(part) for part in path[14:].split("/")]
            try:
                if len(parts) == 1:
                    return self._json(self.app.feature(parts[0]))
                if len(parts) == 2 and parts[1] == "readings":
                    from .review import readings
                    with RecordStore(self.app.db_path, read_only=True) as db:
                        return self._json(readings(db, parts[0], self.app.review))
                if len(parts) == 3 and parts[1] == "subjects":
                    return self._json(self.app.feature_series(parts[0], parts[2]))
            except KeyError:
                return self._error(HTTPStatus.NOT_FOUND, "no such feature or subject")
            except ValueError as error:
                return self._error(HTTPStatus.BAD_REQUEST, str(error))
        if path.startswith("/api/records/"):
            try:
                return self._json(self.app.record(path[13:]))
            except (KeyError, ValueError):
                return self._error(HTTPStatus.NOT_FOUND, "no such record")
        if path.startswith("/api/threads") and self.app.store is None:
            return self._error(HTTPStatus.NOT_FOUND, "Ask is unavailable in review.")
        if path == "/api/threads":
            return self._json(self.app.store.threads())
        if path.startswith("/api/threads/"):
            try:
                return self._json(self.app.store.thread(path[13:]))
            except KeyError:
                return self._error(HTTPStatus.NOT_FOUND, "no such thread")
        self._error(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self):
        """Ask a question: POST /api/threads starts a thread, POST /api/threads/ID/turns asks a follow-up.
        Only this page may ask: a session spends the user's own subscription, so a request from another
        site's page, or one that is not JSON (which a form on another site could send), is refused."""
        path, origin = urlparse(self.path).path, self.headers.get("Origin")
        if origin is not None and urlparse(origin).netloc != self.headers.get("Host"):
            return self._error(HTTPStatus.FORBIDDEN, "questions are asked from this app's own page")
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send a JSON object")
        if path == "/api/threads":
            thread_id = None
        elif path.startswith("/api/threads/") and path.endswith("/turns"):
            thread_id = path[13:-6]
        else:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("the request body must be a JSON object")
            self._json(self.app.ask(thread_id, body.get("question"), body.get("effort"), body.get("as_of")),
                       HTTPStatus.CREATED)
        except KeyError:
            self._error(HTTPStatus.NOT_FOUND, "no such thread")
        except (ValueError, TypeError) as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error))

    def _file(self, name):
        path = STATIC / name
        if not path.is_file() or path.suffix not in _TYPES:
            return self._error(HTTPStatus.NOT_FOUND, "not found")
        self._send(HTTPStatus.OK, _TYPES[path.suffix], path.read_bytes())

    def _json(self, value, status=HTTPStatus.OK):
        self._send(status, "application/json", json.dumps(value).encode("utf-8"))

    def _error(self, status, message):
        self._json({"error": message}, status)

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def make_server(db_path, *, harness=None, host="127.0.0.1", port=0, review=None) -> ThreadingHTTPServer:
    """A server bound to localhost; port 0 picks a free one. Call serve_forever() to run it. `harness` answers
    the questions asked; without one the app only shows."""
    return ThreadingHTTPServer((host, port), partial(Handler, App(db_path, harness=harness, review=review)))


DEFAULT_WORKSPACE = Path.home() / "Stated"


def workspace_path(db_path: Path | None) -> Path:
    if db_path is None:
        db_path = Path("research.sqlite") if Path("research.sqlite").is_file() else DEFAULT_WORKSPACE / "research.sqlite"
    return db_path.resolve()


def _is_the_database(path: Path) -> bool:
    """Whether a published layer file is one made to be the research database itself: a layer of very many
    documents, which has no keyword index and is too large to copy into another database."""
    try:  # Read as it lies, taking no lock and leaving no files beside it.
        with closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)) as db:
            return [tuple(row) for row in db.execute("SELECT writable, keyword_index FROM layers")] == [(0, 0)]
    except sqlite3.Error:
        return False


def prepare_workspace(db_path: Path | None, *, base: Path | None = None, catalog_from: str | None = None) -> tuple[Path, list[str]]:
    """The database the UI will use, set up on first run. A base file made to be the database itself becomes
    it, and is given a layer for the user's own work; a smaller one, given or found beside the database, is
    attached. With neither and `catalog_from`, an address, a new database starts from the catalog listed there,
    whose documents a service holds. Returns the path and lines describing what happened."""
    notes = []
    db_path = workspace_path(db_path)
    if base is not None and _is_the_database(base):
        if db_path.is_file():
            raise ValueError(f"{base} is made to be the research database itself, and {db_path} already exists. Moving "
                             "your own layer into a base is not supported yet: start a new research folder from it by "
                             "naming a database that does not exist with --db")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(base, db_path)  # Moved, not copied: the file is tens of gigabytes.
        notes.append(f"Created your research folder at {db_path.parent}: {Path(base).resolve()} is now {db_path}")
        base = None
    if not db_path.is_file() and base is None and catalog_from is not None and not db_path.with_name("base.sqlite").is_file():
        from ..catalog.hosted import service_address
        from ..catalog.pull import start_from_catalog
        db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            started = start_from_catalog(db_path, catalog_from, layer="fund")
        except ValueError as error:
            raise ValueError(f"{error}. To start with no base layer, run with --empty") from None
        notes.append(f"Created your research folder at {db_path.parent} on the {started.layer} layer's catalog, version {started.version}")
        notes.append(f"Filings are read from {service_address() or 'no service (STATED_SERVICE=0)'} as your agents open and search "
                     "them, and up to 1 GB of their text is kept here. That service logs the questions searched. To keep "
                     "everything on this machine, start from the full base file with --base: see the base layer guide")
    if not db_path.is_file():
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with RecordStore(db_path, layer="fund"):
            pass
        notes.append(f"Created your research folder at {db_path.parent}")
    with RecordStore(db_path) as db:
        if db.start_own_layer("fund"):  # A published layer file put in place as the database.
            notes.append("Your work goes in a layer of its own, on the "
                         + " and ".join(f"{l.name} layer, version {l.version}" for l in db.layers() if not l.writable))
        attached = [l for l in db.layers() if not l.writable]
        found = db_path.with_name("base.sqlite")
        if base is None and not attached and found.is_file() and not _is_the_database(found):
            base = found
        if base is not None:
            result = db.attach_layer(base)
            notes.append(f"Attached the {result.name} layer, version {result.version}, from {Path(base).resolve()}")
        elif not attached:
            notes.append("No base layer yet: run once with --base FILE")
    return db_path, notes


def serve(db_path=None, *, harness_name="claude-code", port=8765, base=None, contact=None, open_browser=True, empty=False) -> int:
    """Run the app until interrupted, setting the workspace up on first run and installing the bundled skills
    for the harness, which feature runs use and whose sessions answer the questions asked; returns the exit
    status."""
    if harness_name not in HARNESSES:
        raise ValueError(f"unknown harness {harness_name}; choose from {', '.join(HARNESSES)}")
    harness = HARNESSES[harness_name]()
    if not SKILLS.is_dir():
        raise ValueError(f"the bundled skills are missing from {SKILLS}")
    from ..catalog.pull import BASE
    db_path, notes = prepare_workspace(None if db_path is None else Path(db_path), base=None if base is None else Path(base),
                                       catalog_from=None if empty else BASE)
    for note in notes:
        print(note)
    if contact is not None:
        if "@" not in contact:
            raise ValueError('--contact needs a name and an email, such as "Your Name you@example.com"')
        db_path.with_name("contact.txt").write_text(contact.strip() + "\n", encoding="utf-8")
        print(f"Saved your contact in {db_path.with_name('contact.txt')}; it is sent only to SEC.gov")
    if written := install_skills(harness):
        print(f"Installed the {' and '.join(written)} skill(s) for {harness.name} in {harness.skills_directories()[0]}")
    return run_app(db_path, harness=harness, port=port, open_browser=open_browser)


def run_app(db_path: Path, *, harness=None, port=8765, open_browser=True, review=None, block=True):
    try:
        server = make_server(db_path, harness=harness, port=port, review=review)
    except OSError as error:
        if error.errno in (48, 98):  # Address in use, on macOS and Linux.
            raise ValueError(f"Port {port} is already in use, perhaps by another `stated ui`. "
                             f"Stop it, or run with --port {port + 1}.") from None
        raise
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Stated at {url} for {db_path.parent}")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    if not block:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
