"""Public Python API for Stated."""

import sys as _sys

from .storage.records import (
    Citation, CitationPage, Connections, Contribution, DocumentContext, Expansion, Layer, Link, Merge,
    Passage, Reached, Record, RecordPage, RelationUsage, SourceSegment,
)
from .storage.store import RecordStore
from .api import Feature
from .documents import Documents
from .tables import TableFeature, join_tables
from .analytics.peers import mix_adjusted_growth
from .analytics.geography import geographic_exposure
from .analytics.revenue import revenue_quality
from .analytics.annual_revenue import extract_revenue
from .analytics.returns import align_returns, factor_returns
from .answers import AnswerCheck, check_answer
from .features.formulas import ModelCheck, VariableCheck, evaluate
from .catalog.layers import LayerAttachment, LayerExport
from .catalog.layer_writer import LayerWriter
from .retrieval.context import ContextWriter, OpenRouterContextWriter, write_document_context
from .retrieval.embedding import Embedder, OpenAIEmbedder, OpenRouterEmbedder, embed_source
from .retrieval.reranking import OpenRouterReranker, Reranker, ScoredSegment
from .retrieval.rse import ExtractedSegment, extract_segments
from .retrieval import RetrievalResult, retrieve

__all__ = ["Documents", "Feature", "TableFeature", "join_tables", "mix_adjusted_growth", "extract_revenue", "revenue_quality", "geographic_exposure", "align_returns", "factor_returns", "Citation", "CitationPage", "Connections", "Contribution", "DocumentContext", "Expansion", "Layer", "Link", "Merge", "Passage", "Reached", "Record", "RecordPage", "RecordStore", "RelationUsage", "SourceSegment",
           "AnswerCheck", "check_answer", "ModelCheck", "VariableCheck", "evaluate", "LayerAttachment", "LayerExport", "LayerWriter", "ContextWriter", "OpenRouterContextWriter", "write_document_context",
           "Embedder", "OpenAIEmbedder", "OpenRouterEmbedder", "embed_source",
           "OpenRouterReranker", "Reranker", "ScoredSegment", "ExtractedSegment", "extract_segments",
           "RetrievalResult", "retrieve"]


# Keep historical module paths usable by notebooks, serialized objects and test patches.
from .analytics import annual_revenue, exposures, factor_fit, factor_reports, factor_validation, factors
from .analytics import geography, market, peers, returns, revenue
from .catalog import base_daily, base_disclosures, hosted, layer_references, layer_writer, layers
from .catalog import pull, release_import, releases
from .features import derived, execution as feature_runs, formulas, imported as table_features
from .features import reading as single_reading, redactions, relationships
from .retrieval import _beta, context, embedding, filing_search, reranking, rse, vector_index
from .storage import chunking, store

for _name in (
    "annual_revenue", "exposures", "factor_fit", "factor_reports", "factor_validation", "factors", "geography",
    "market", "peers", "returns", "revenue", "base_daily", "base_disclosures", "hosted", "layer_references",
    "layer_writer", "layers", "pull", "release_import", "releases", "derived", "feature_runs", "formulas",
    "table_features", "single_reading", "redactions", "relationships", "_beta", "context", "embedding",
    "filing_search", "reranking", "rse", "vector_index", "chunking", "store",
):
    _sys.modules[f"{__name__}.{_name}"] = globals()[_name]
