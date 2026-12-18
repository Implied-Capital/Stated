"""Public Python API for Stated."""

import sys as _sys

from .store import Citation, CitationPage, Connections, Contribution, DocumentContext, Expansion, Layer, Link, Merge, Passage, Reached, Record, RecordPage, RecordStore, RelationUsage, SourceSegment
from .api import Feature
from .documents import Documents
from .tables import TableFeature, join_tables
from .peers import mix_adjusted_growth
from .geography import geographic_exposure
from .revenue import revenue_quality
from .annual_revenue import extract_revenue
from .returns import align_returns, factor_returns
from .answers import AnswerCheck, check_answer
from .features.formulas import ModelCheck, VariableCheck, evaluate
from .layers import LayerAttachment, LayerExport
from .layer_writer import LayerWriter
from .context import ContextWriter, OpenRouterContextWriter, write_document_context
from .embedding import Embedder, OpenAIEmbedder, OpenRouterEmbedder, embed_source
from .reranking import OpenRouterReranker, Reranker, ScoredSegment
from .rse import ExtractedSegment, extract_segments
from .retrieval import RetrievalResult, retrieve

__all__ = ["Documents", "Feature", "TableFeature", "join_tables", "mix_adjusted_growth", "extract_revenue", "revenue_quality", "geographic_exposure", "align_returns", "factor_returns", "Citation", "CitationPage", "Connections", "Contribution", "DocumentContext", "Expansion", "Layer", "Link", "Merge", "Passage", "Reached", "Record", "RecordPage", "RecordStore", "RelationUsage", "SourceSegment",
           "AnswerCheck", "check_answer", "ModelCheck", "VariableCheck", "evaluate", "LayerAttachment", "LayerExport", "LayerWriter", "ContextWriter", "OpenRouterContextWriter", "write_document_context",
           "Embedder", "OpenAIEmbedder", "OpenRouterEmbedder", "embed_source",
           "OpenRouterReranker", "Reranker", "ScoredSegment", "ExtractedSegment", "extract_segments",
           "RetrievalResult", "retrieve"]


# Keep existing module imports and pickled references pointing at the same objects.
from .features import derived, execution as feature_runs, formulas, imported as table_features
from .features import reading as single_reading, redactions, relationships

for _name in ("derived", "feature_runs", "formulas", "table_features", "single_reading", "redactions", "relationships"):
    _sys.modules[f"{__name__}.{_name}"] = globals()[_name]
