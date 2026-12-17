"""Text of Sources a database knows but does not hold, read from a service and kept in a cache of limited size.

A research folder need not hold the documents it reads. One started from a catalog (a layer that names its
documents by record, hash and length, as the base layer's catalog does) has nothing else of them; a document's
text is asked of a service (`stated serve`), checked against that hash, and kept as a file named for the hash in
`text-cache` beside the database. The service is the base layer's own unless $STATED_SERVICE names another, such
as one a firm runs for itself over the downloaded base; $STATED_SERVICE=0 asks none. The cache holds up to $STATED_TEXT_CACHE_MB megabytes (default 1000): past that, the texts read least
recently are removed, and read from the service again when wanted. Nothing in the database points at the cache,
so a citation into a document does not depend on its text being there.

The cutoff is the database's to apply: a caller asks for a Source only after its own store has found the record
at its cutoff. The date is passed to the service as well, which refuses what it would not show a reader then.
"""

from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
from random import random
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

_AGENT = {"User-Agent": "stated"}
SERVICE = "https://api.statedlabs.com"  # The service that holds the base layer's documents. It logs the questions searched.
DEFAULT_CACHE_MB = 1000
_WAITS = (1, 2, 4)  # Seconds before each further try of a read the service did not answer, give or take half.
_BUSY = (429, 502, 503, 504)  # Too many requests, or the service was restarting or slow behind its proxy.
_LONGEST_WAIT = 30


def service_address() -> str | None:
    """Where a catalog's documents are read from: $STATED_SERVICE, else the base layer's own service. None when
    $STATED_SERVICE is 0, which turns reading from a service off."""
    address = (os.environ.get("STATED_SERVICE", "").strip() or SERVICE).rstrip("/")
    if address == "0":
        return None
    if not address.startswith(("http://", "https://")):
        raise ValueError("STATED_SERVICE must be an http or https address")
    return address


def cache_limit() -> int:
    """The most bytes of text the cache keeps."""
    given = os.environ.get("STATED_TEXT_CACHE_MB", "").strip()
    try:
        megabytes = float(given) if given else DEFAULT_CACHE_MB
    except ValueError:
        megabytes = -1
    if not megabytes >= 0:
        raise ValueError("STATED_TEXT_CACHE_MB must be a number of megabytes, 0 or more")
    return int(megabytes * 1_000_000)


class TextCache:
    """Whole texts as files named for their SHA-256. Safe for several processes at once: a file appears complete
    or not at all, and one removed while another process wanted it is simply fetched again."""

    def __init__(self, directory: str | Path, *, limit: int):
        self.directory, self.limit = Path(directory), limit

    def read(self, digest: str) -> bytes | None:
        path = self.directory / digest
        try:
            body = path.read_bytes()
            os.utime(path)  # Read now, so removed last.
        except FileNotFoundError:
            return None
        return body if sha256(body).hexdigest() == digest else None  # A damaged file is fetched again.

    def write(self, digest: str, body: bytes) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.directory, prefix=".part-", delete=False) as part:
            part.write(body)
        os.replace(part.name, self.directory / digest)
        self._trim(keep=digest)

    def _trim(self, keep: str) -> None:
        """Remove the texts read least recently until the cache is within its limit, sparing the one just written."""
        held = []
        for path in self.directory.iterdir():
            try:
                if not path.name.startswith(".part-"):
                    held.append((path.stat().st_mtime, path.name, path.stat().st_size, path))
            except FileNotFoundError:
                pass
        total = sum(size for _, _, size, _ in held)
        for _, name, size, path in sorted(held):
            if total <= self.limit:
                break
            if name != keep:
                path.unlink(missing_ok=True)
                total -= size


def _pause(wait: float, asked) -> float:
    """How long to wait before the next try: the step, spread so that a run's workers do not all return at once,
    or the seconds the service asked for in Retry-After when that is longer."""
    try:
        asked = min(float(asked), _LONGEST_WAIT)
    except (TypeError, ValueError):
        asked = 0
    return max(wait * (0.5 + random()), asked)


def _ask(address: str, path: str, query: dict, missing: str, open_url=urlopen) -> dict:
    """A service's answer to one read. KeyError(missing) when it has nothing by that name, or does not show it
    at the cutoff; RuntimeError when it cannot be reached or answers with something else. A read is safe to
    repeat, so one that fails to connect, or that the service is too busy to answer, is tried again after each
    of _WAITS before it is an error."""
    query = {name: value for name, value in query.items() if value is not None}
    url = f"{address}{path}" + (f"?{urlencode(query, doseq=True)}" if query else "")
    for wait in (*_WAITS, None):
        try:
            with open_url(Request(url, headers=_AGENT), timeout=60) as response:
                answer = json.loads(response.read())
        except HTTPError as error:
            if error.code == 404:
                raise KeyError(missing) from None
            if wait is not None and error.code in _BUSY:
                sleep(_pause(wait, error.headers.get("Retry-After") if error.headers else None))
                continue
            try:
                said = json.loads(error.read())["error"]
            except (ValueError, KeyError, TypeError):
                said = f"HTTP {error.code}"
            raise RuntimeError(f"{address} refused the request: {said}") from None
        except (OSError, HTTPException) as error:  # No connection, one that timed out, or one cut off mid-answer.
            if wait is not None:
                sleep(_pause(wait, None))
                continue
            raise RuntimeError(f"could not reach {address}: {getattr(error, 'reason', error)}") from None
        except ValueError:
            answer = None
        break
    if not isinstance(answer, dict):
        raise RuntimeError(f"{url} did not answer as a Stated service does")
    return answer


def fetch_text(address: str, source_id: str, *, as_of: str | None = None, open_url=urlopen) -> bytes:
    """A Source's whole text from a service, as UTF-8."""
    answer = _ask(address, f"/v1/filings/{quote(source_id, safe='')}/text", {"as_of": as_of}, source_id, open_url)
    if not isinstance(answer.get("text"), str):
        raise RuntimeError(f"{address} did not answer with the text of {source_id}")
    return answer["text"].encode("utf-8")


def search(address: str, query: str, *, as_of: str | None = None, company: str | None = None,
           filings: tuple[str, ...] = (), limit: int = 50, between: int | None = None, open_url=urlopen):
    """The first stage of a search, made by a service: the candidate passages inside one company's documents,
    inside named ones, or with neither among every document it holds; the passages between hits fewer than
    `between` apart; and how the candidates were chosen. Each passage is (source_id, start_byte, end_byte,
    text). The service keeps the question."""
    answer = _ask(address, "/v1/search", {"q": query, "as_of": as_of, "company": company, "filing": list(filings) or None,
                                          "limit": limit, "between": between}, company or ", ".join(filings) or "every document", open_url)
    try:
        cut = lambda name: tuple((p["source_id"], int(p["start_byte"]), int(p["end_byte"]), str(p["text"]))
                                 for p in answer.get(name) or ())
        return cut("passages"), cut("intervening"), str(answer["stage_one"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeError(f"{address} did not answer the search as a Stated service does") from None


def searches_everything(address: str, open_url=urlopen) -> bool:
    """Whether a service answers a search that names no company and no document. One that predates such
    searches, or has no index over its documents, does not say so and is not asked."""
    return _ask(address, "/v1", {}, address, open_url).get("search_everything") is True


def text_elsewhere(database: Path, source_id: str, digest: str, size: int, *, as_of: str | None = None) -> bytes | None:
    """The text of a Source the database does not hold, from the cache or else the service, or None when no
    service is named. Text that does not match the hash and length the database holds is refused and not kept."""
    address = service_address()
    if address is None:
        return None
    cache = TextCache(database.parent / "text-cache", limit=cache_limit())
    body = cache.read(digest)
    if body is None:
        body = fetch_text(address, source_id, as_of=as_of)
        if len(body) != size or sha256(body).hexdigest() != digest:
            raise ValueError(f"{address} gave text for {source_id} that does not match the hash this database holds for it")
        cache.write(digest, body)
    return body
