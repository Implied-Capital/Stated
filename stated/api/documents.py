"""Load local text into a Stated workspace without fetching a catalog or calling a model."""

from dataclasses import dataclass
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from ..storage.chunking import split_ranges
from ..utils.dates import _day, _source_time
from ..utils.frames import _check_frame, _cik, _pandas
from ..storage.store import RecordStore


def _available(value):
    text = str(value)
    if len(text) == 10:
        return _day(text, "available")
    stamp = _source_time({"published": text})
    if not stamp:
        raise ValueError("available needs a date or a timestamp with a timezone")
    return stamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _entities(store, key):
    # Resolve once per import, including entities in an attached filing catalog.
    found = {}
    for identity, value in store._db.execute(
            "SELECT id, json_extract(attributes, ?) FROM records WHERE kind = 'Entity'", ("$." + key,)):
        if value is not None:
            label = _cik(value) if key == "cik" else value
            found[label] = identity if label not in found else None
    return found


def _text(row, root):
    if "path" in row:
        path = root / Path(row["path"]).expanduser()
        with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as stream:
            text = stream.read().decode("utf-8")
    else:
        text = row["text"]
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        raise ValueError("expected nonblank UTF-8 text")
    return text


@dataclass(frozen=True)
class Documents:
    """A named document type in a local database. Constructing this handle performs no I/O."""

    document_type: str
    db: str | Path

    def __post_init__(self):
        if not isinstance(self.document_type, str) or not self.document_type.strip():
            raise ValueError("Supply a nonblank document type")
        object.__setattr__(self, "document_type", self.document_type.strip())
        object.__setattr__(self, "db", Path(self.db).expanduser().resolve())

    def add(self, data, *, author_id="stated-python"):
        """Atomically import a DataFrame or local CSV. Return the number of new documents.

        Use available, one of cik or subject, and one of text or path. Optional metadata:
        company, title, publisher and url. Paths are relative to the CSV or working directory.
        """
        if os.environ.get("STATED_AS_OF") or os.environ.get("STATED_READ_ONLY") == "1":
            raise ValueError("Import outside a fixed-cutoff or read-only session")
        if not isinstance(author_id, str) or not author_id.strip():
            raise ValueError("Supply a nonblank author_id")
        pd = _pandas()
        root = Path.cwd()
        if isinstance(data, (str, Path)):
            path = Path(data).expanduser()
            root = path.parent
            data = pd.read_csv(path, dtype=str, keep_default_na=False)
        _check_frame(data, "documents", {"available"})
        if ("text" in data) == ("path" in data) or ("cik" in data) == ("subject" in data):
            raise ValueError("Supply text or path and cik or subject, one column from each pair")
        key = "cik" if "cik" in data else "subject"
        self.db.parent.mkdir(parents=True, exist_ok=True)
        added = 0
        with RecordStore(self.db) as store, store._db:
            store._db.execute("BEGIN IMMEDIATE")
            entities = _entities(store, key)
            for index, values in enumerate(data.itertuples(index=False, name=None), 1):
                row = dict(zip(data.columns, values, strict=True))
                try:
                    added += self._add(store, entities, key, row, root, author_id)
                except (OSError, ValueError, TypeError, EOFError) as error:
                    raise ValueError(f"Document row {index}: {error}") from error
        return added

    def _add(self, store, entities, key, row, root, author):
        def field(name):
            value = row.get(name)
            return "" if _pandas().isna(value) else str(value).strip()

        label = _cik(row[key]) if key == "cik" else field(key)
        if not label or (label in entities and entities[label] is None):
            raise ValueError(f"Missing or ambiguous {key} {label!r}")
        published = _available(row["available"])
        attrs = dict(document_type=self.document_type, published=published, redistributable=False)
        for name in ("publisher", "url"):
            if value := field(name):
                attrs[name] = value
        if url := attrs.get("url"):
            parsed = urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError("url must be an HTTP or HTTPS URL")
        title = field("title") or f"{field('company') or label} · {self.document_type} · {published[:10]}"
        text = _text(row, root)
        content = text.encode()
        digest = sha256(content).hexdigest()
        if label not in entities:
            entity = store._insert_record("Entity", field("company") or label, store._encode({key: label}), author)
            entities[label] = entity.id
        entity_id = entities[label]
        # A repeated delivery must not create a second latest document or silently revise evidence.
        identity = str(uuid5(NAMESPACE_URL, json.dumps(["stated:document", entity_id, self.document_type, published])))
        existing = store._db.execute(
            """SELECT r.text, r.attributes, s.text_sha256 FROM records r
               LEFT JOIN source_content s ON s.source_key = r.record_key WHERE r.id = ?""", (identity,)).fetchone()
        if existing:
            if (existing[0], json.loads(existing[1]), existing[2]) != (title, attrs, digest):
                raise ValueError(f"Conflicting {self.document_type} for {label} at {published}")
            return 0
        source = store._insert_source(title, store._encode(attrs), author, content, digest, record_id=identity)
        store._insert_link(source.id, entity_id, "about", "", author, as_of=published[:10])
        store._insert_passages(store._record_key(source.id), split_ranges(text))
        return 1

    def search(self, query, *, as_of, limit=10):
        """Search visible passages by keyword, locally. Offsets refer to the original UTF-8 text."""
        columns = ["source_id", "title", "available", "url", "text", "start_byte", "end_byte"]
        rows = []
        with RecordStore(self.db, as_of=_day(as_of, "as_of"), read_only=True) as store:
            for hit in store.search_documents(query, document_type=self.document_type, limit=limit):
                source = store.read(hit.source_id)
                rows.append((source.id, source.text, source.attributes["published"], source.attributes.get("url"),
                             hit.text, hit.start_byte, hit.end_byte))
        return _pandas().DataFrame(rows, columns=columns)
