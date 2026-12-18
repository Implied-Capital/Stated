"""Search one filing at the reader's cutoff. Headers are for ranking only."""

from bisect import bisect_right
from collections import Counter
from contextlib import closing
from dataclasses import replace
from functools import lru_cache
import os
import re
import sqlite3
from threading import Lock

from ..catalog import hosted
from ..storage.chunking import split_ranges
from .embedding import embedder_from_environment
from .reranking import OpenRouterReranker, render_passage, reranker_off
from .rse import extract_segments
from ..storage.records import DocumentContext, SourceSegment


_LIMIT = 64
_STOP = frozenset(("a an the it in is on was will of over for with what where who did how why to and would based "
                   "as which at by you are or be there that its into does from year much many company this during "
                   "any has have had their per using please s").split())


def _chunks(doc, text, body):
    headings = iter(re.finditer(rb"(?m)^(#{1,6})[ \t]+([^\n]+)", body))
    heading, path = next(headings, None), {}
    for a, b in split_ranges(text, max_chars=800):
        while heading and heading.start() < min(a + 45, b):
            depth = len(heading[1])
            path = {level: title for level, title in path.items() if level < depth}
            path[depth] = " ".join(heading[2].decode().strip("* ").split())[:120]
            heading = next(headings, None)
        context = DocumentContext(doc.id, doc.text, " / ".join(path.values()), doc.author_id, doc.updated_at, {})
        yield SourceSegment(doc.id, a, b, body[a:b].decode(), context)


def _keywords(chunks, query):
    # Compute BM25 within this filing, independent of later documents in the workspace.
    words = dict.fromkeys(word for word in re.findall("[a-z0-9]+", query.lower()) if word not in _STOP)
    if not words:
        return []
    expression = " OR ".join(f'"{word}"' for word in words)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE fts USING fts5(text, tokenize='porter unicode61')")
        db.executemany("INSERT INTO fts(rowid, text) VALUES (?, ?)",
                       ((i, render_passage(c)) for i, c in enumerate(chunks)))
        return [i for i, in db.execute("SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY rank, rowid LIMIT ?",
                                      (expression, _LIMIT))]


def _fuse(dense, lexical):
    weights = Counter()
    for ranking in (dense, lexical):
        for rank, i in enumerate(dict.fromkeys(ranking), 1):
            weights[i] += 1 / (60 + rank)
    return [i for i, _ in weights.most_common(_LIMIT)]


def _overlaps(chunks, hits, body):
    # Stored embeddings may span more than one of the 800-character chunks.
    ends = [c.end_byte for c in chunks]
    for hit in hits:
        a, b = hit.start_byte, hit.end_byte
        if (hit.source_id != chunks[0].source_id or not 0 <= a < b <= len(body)
                or body[a:b] != hit.text.encode()):
            raise ValueError("search hit does not match the selected filing")
        i = bisect_right(ends, a)
        while i < len(chunks) and chunks[i].start_byte < b:
            yield i
            i += 1


def _ranges(chunks, indices, scores, budget=16, *, span=15):
    # Count characters for the secondary limits. The binding budget is 16 source
    # chunks across all segments, including intervening unscored chunks.
    aligned = [None] * len(chunks)
    for i, score in zip(indices, scores, strict=True):
        aligned[i] = score
    raw = [replace(c, document_context=None) for c in chunks]
    segments = extract_segments(raw, aligned, count_tokens=len, max_segment_tokens=12000,
                                max_total_tokens=12800, max_segment_passages=span,
                                max_total_passages=budget, max_segments=budget)
    starts = {c.start_byte: i for i, c in enumerate(chunks)}
    ranges = []
    for result in segments:
        segment = result.segment
        start, size = segment.start_byte, 0
        for i in range(starts[start], len(chunks)):
            chunk = chunks[i]
            if size + len(chunk.text) > 2000:
                ranges.append((start, chunk.start_byte))
                start, size = chunk.start_byte, 0
            size += len(chunk.text)
            if chunk.end_byte == segment.end_byte:
                break
        ranges.append((start, segment.end_byte))
    return sorted(ranges)


class LocalSearch:
    """Select passages inside one private document without sending it to a retrieval provider."""

    def ranges(self, db, doc, query, *, limit=16):
        text = db.read_source_text(doc.id)
        body = text.encode()
        chunks = list(_chunks(doc, text, body))
        if len(chunks) <= min(limit, 16):
            return [(a, b) for a, b in split_ranges(text) if body[a:b].strip()]
        # RSE aligns scores by source position. Preserve BM25 order after that alignment,
        # tapering the weight from 1 to 0.5 across the passage budget.
        budget = min(limit, 16)
        indices = _keywords(chunks, query)[:budget]
        return _ranges(chunks, indices, (1 - rank / (2 * budget) for rank in range(len(indices))), budget, span=5)


class FilingSearch:
    """One run's providers and query embeddings. No documents or readings are cached here."""

    def __init__(self, *, reranker, embedder=None):
        self.reranker, self.embedder = reranker, embedder
        self._lock = Lock()
        self._vector = lru_cache(maxsize=64)(lambda query: embedder.embed([query])[0])

    @classmethod
    def configured(cls):
        if reranker_off():
            raise ValueError("filing search requires a reranker, disabled by STATED_RERANKER=0")
        model = os.environ.get("STATED_RERANKER_MODEL", "cohere/rerank-5-fast")
        # Small documents need neither a ranking request nor a provider key.
        scorer = OpenRouterReranker(model) if os.environ.get("OPENROUTER_API_KEY", "").strip() else None
        return cls(reranker=scorer, embedder=embedder_from_environment())

    def _nearest(self, db, source_id, query):
        held, elsewhere = db.text_held([source_id])
        if elsewhere:
            address = hosted.service_address()
            if not address:
                raise ValueError("reading from the base service is turned off")
            hits, _, _ = hosted.search(address, query, as_of=db.as_of, filings=elsewhere, limit=_LIMIT)
            return tuple(SourceSegment(*hit) for hit in hits)
        total, embedded = db.count_passages(held)
        if not total or total != embedded or not self.embedder or self.embedder.model != db.vector_model():
            raise ValueError(f"filing search needs matching embeddings. Run stated chunk {source_id} "
                             "with an embedding key")
        with self._lock:
            vector = self._vector(query)
        return db.nearest_passages(vector, source_ids=held, limit=_LIMIT)

    def ranges(self, db, doc, query, *, limit=16):
        """Return exact byte ranges in source order. A successful search can select no evidence."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("supply a nonblank filing question")
        if type(limit) is not int or limit < 1:
            raise ValueError("the passage limit must be a positive integer")
        budget = min(limit, 16)
        text = db.read_source_text(doc.id)
        body = text.encode()
        chunks = list(_chunks(doc, text, body))
        if len(chunks) <= 16:
            whole = [(a, b) for a, b in split_ranges(text) if body[a:b].strip()]
            if len(whole) <= limit:
                return whole
        if self.reranker is None:
            raise ValueError("Set OPENROUTER_API_KEY to score passages in long filings")
        indices = list(range(len(chunks)))
        if len(chunks) > _LIMIT:
            hits = self._nearest(db, doc.id, query)
            if not hits:
                raise ValueError(f"no indexed passages returned for {doc.id}")
            indices = _fuse(_overlaps(chunks, hits, body), _keywords(chunks, query))
        raw = self.reranker.score(query, [chunks[i] for i in indices])
        return _ranges(chunks, indices, (self.reranker.transform(s) for s in raw), budget)
