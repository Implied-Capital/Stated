"""Search → candidate scoring → RSE with penalties for unreturned passages."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .embedding import Embedder
from ..catalog.hosted import search as search_service, searches_everything, service_address
from .reranking import Reranker, ScoredSegment
from .rse import ExtractedSegment, extract_segments
from ..storage.records import SourceSegment
from ..storage.store import EXACT_VECTORS, RecordStore
from .vector_index import open_index


@dataclass(frozen=True)
class RetrievalResult:
    excerpts: tuple[ExtractedSegment, ...]
    scored_passages: tuple[ScoredSegment, ...]  # Raw provider scores, in search order.
    transformed_scores: tuple[float, ...]  # RSE inputs, aligned with scored_passages.
    stage_one: str = "keyword"  # How the candidates were chosen: "every passage", "embedding" or "keyword".


def candidates(db: RecordStore, query: str, *, source_ids: Iterable[str] | None = None,
               embedder: Embedder | None = None, limit: int = 50) -> tuple[tuple[SourceSegment, ...], str]:
    """The passages to hand the reranker, and how they were chosen.

    A search inside named Sources takes every passage when there are no more than `limit`: the reranker
    reads them all, and nothing is lost to a first cut. With more, it takes the nearest by embedding when
    every one of those passages has an embedding of the embedder's model. Otherwise passages are found by
    the query's words. A failed embedding call falls back to words.

    A search of everything takes the nearest by embedding too: through the database's index when one was
    built (vector_index.py), and otherwise when the database holds no more than EXACT_VECTORS embeddings and
    every passage a read at the cutoff sees has one. A larger database with no index, or a small one with
    passages that were never embedded, is searched by words.

    Words find only passages in the keyword index, which a layer of very many documents may go without. A
    search inside such documents that cannot go by embedding is an error, not an empty answer. A search of
    everything by words covers the layers that have a keyword index.
    """
    if source_ids is not None:
        source_ids = tuple(source_ids)
        passages, embedded = db.count_passages(source_ids)
        if passages <= limit:
            return db.every_passage(source_ids), "every passage"
        by_words = db.keyword_indexed(source_ids)
        if embedder is not None and embedded == passages and db.vector_model() == embedder.model:
            try:
                return db.nearest_passages(embedder.embed([query])[0], source_ids=source_ids, limit=limit), "embedding"
            except RuntimeError:
                if not by_words:
                    raise
        elif not by_words:
            raise ValueError(
                f"these documents have {passages} passages and are not in the keyword index, so they are searched "
                f"by embedding: " + ("set OPENAI_API_KEY or OPENROUTER_API_KEY" if embedder is None else
                                     f"{passages - embedded} passages have no embedding of {embedder.model}"))
    elif embedder is not None and db.vector_model() == embedder.model:
        index, whole = open_index(db._path), False
        if index is None and db.vectors_within(EXACT_VECTORS):
            passages, embedded = db.count_passages()
            whole = passages and embedded == passages
        if whole or index is not None and index.model == embedder.model:
            try:
                vector = embedder.embed([query])[0]
                if index is None:
                    return db.nearest_passages(vector, limit=limit), "embedding"
                return db.nearest_passages(vector, shortlist=index.nearest(vector, as_of=db.as_of), after=index.through,
                                           limit=limit), "embedding"
            except RuntimeError:
                pass  # The model could not be reached: the query's words still find what they can.
    return db.search_documents(query, source_ids=source_ids, limit=limit), "keyword"


def retrieve(db: RecordStore, query: str, *, reranker: Reranker,
             count_tokens: Callable[[str], int], source_ids: Iterable[str] | None = None,
             about: str | None = None, embedder: Embedder | None = None,
             candidate_limit: int = 50, **selection) -> RetrievalResult:
    """Score only the candidates; unreturned intervening passages receive the RSE penalty.

    `about` searches every Source about one record, such as a company, in place of named Sources.

    Documents whose text this database does not hold are searched by the service the environment names
    (hosted.py), which keeps the question: it returns its candidates and the passages between them, and they
    join the local ones before scoring. What it returns for a document this database does not show at its
    cutoff is dropped. With no service named, only documents held here are searched. A search of everything
    asks the service too, when this database has a catalog layer and the service says it answers a search
    that names no company; one that does not is left out, and the search covers what is held here.
    """
    # Reject invalid budgets before performing paid calls, including on empty searches.
    extract_segments((), (), count_tokens=count_tokens, **selection)
    if about is not None:
        if source_ids is not None:
            raise ValueError("give source_ids or about, not both")
        source_ids = db.source_ids_about(about)
    between = selection.get("max_segment_passages", 32)
    elsewhere, address, everything = (), None, source_ids is None
    if not everything:
        source_ids, elsewhere = db.text_held(source_ids)
        address = service_address() if elsewhere else None
    elif any(layer.catalog for layer in db.layers()):
        address = service_address()
        if address is not None and not searches_everything(address):
            address = None
    if address is not None and not everything and not source_ids:
        found, intervening, stage_one = (), (), None  # Nothing to search here.
    else:
        found, stage_one = candidates(db, query, source_ids=source_ids, embedder=embedder, limit=candidate_limit)
        intervening = db._rse_intervening_passages(found, between)
    if address is not None:
        # One company's documents are named by the company; a list of them could be thousands long.
        scope = {} if everything else {"company": about} if about is not None else {"filings": elsewhere}
        theirs, their_gaps, how = search_service(address, query, as_of=db.as_of, limit=candidate_limit, between=between, **scope)
        seen = db.held_elsewhere(passage[0] for passage in theirs + their_gaps) if everything else set(elsewhere)
        found += tuple(SourceSegment(*passage) for passage in theirs if passage[0] in seen)
        intervening += tuple(SourceSegment(*passage) for passage in their_gaps if passage[0] in seen)
        stage_one = f"service: {how}" if stage_one is None else f"{stage_one}; service: {how}"
    raw = reranker.score(query, found) if found else ()
    scores = tuple(reranker.transform(score) for score in raw)
    excerpts = extract_segments(found + intervening,
                                scores + (None,) * len(intervening),
                                count_tokens=count_tokens, **selection)
    return RetrievalResult(excerpts, tuple(ScoredSegment(s, score) for s, score in zip(found, raw)),
                           scores, stage_one)
