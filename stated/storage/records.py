"""Graph records, evidence and result types shared by storage and its readers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Record:
    id: str
    kind: str
    text: str
    attributes: dict[str, object]
    author_id: str  # Last editor.
    created_by: str  # The record's creator; updates never change it.
    updated_at: str
    as_of: str  # The date the contents are as of: the cutoff the writer worked at, or the date of the write.
    layer: str  # The layer that owns the record; only the workspace's own layer accepts edits.


@dataclass(frozen=True)
class Link:
    id: str
    from_id: str
    to_id: str
    relation: str
    explanation: str
    author_id: str  # Last editor.
    created_by: str
    updated_at: str
    as_of: str
    layer: str


@dataclass(frozen=True)
class Layer:
    name: str
    version: str  # Empty for the workspace's own layer.
    writable: bool
    content_sha256: str | None = None  # Set for published layers, over their canonical contents.
    exported_at: str | None = None
    keyword_index: bool = True  # Whether its passages can be found by their words.
    catalog: bool = False  # Whether it names its documents without carrying their text, which a service holds.


@dataclass(frozen=True)
class Connections:
    links: tuple[Link, ...]
    has_more: bool
    records: dict[str, Record]  # The other end of each returned link, by ID.


@dataclass(frozen=True)
class Reached:
    record: Record
    depth: int  # 0 for a seed.
    path: tuple[Link, ...]  # Links from a seed to this record, in traversal order.


@dataclass(frozen=True)
class Expansion:
    reached: tuple[Reached, ...]  # Seeds first, then breadth-first; each record once.
    capped: tuple[str, ...]  # Records with more matching links than per_record_limit.
    has_more: bool  # The overall limit stopped the walk.


@dataclass(frozen=True)
class RecordPage:
    records: tuple[Record, ...]
    has_more: bool


@dataclass(frozen=True)
class LinkPage:
    links: tuple[Link, ...]
    has_more: bool


@dataclass(frozen=True)
class Citation:
    record: Record  # The citing record's current contents.
    source_id: str
    start_byte: int
    end_byte: int


@dataclass(frozen=True)
class CitationPage:
    citations: tuple[Citation, ...]
    has_more: bool


@dataclass(frozen=True)
class RelationUsage:
    relation: str
    from_kind: str
    to_kind: str
    links: int


@dataclass(frozen=True)
class Contribution:
    records: dict[str, Record]  # Keyed by the caller's ref.
    links: tuple[Link, ...]  # Explicit links only; citation links are not repeated here.


@dataclass(frozen=True)
class Merge:
    """The outcome of folding a duplicate record into the one kept."""
    keep_id: str
    duplicate_id: str
    moved: int  # Links moved from the duplicate to the kept record.
    dropped: int  # Links the duplicate had that the kept record already had.


@dataclass(frozen=True)
class FilledVariable:
    key: str
    stored: object  # The value before the fill.
    value: object  # The formula's result, now stored.
    id: str  # The Variable holding it: the output itself, or a new version of it when the output could not be edited.


@dataclass(frozen=True)
class ModelFill:
    model_id: str  # The Model, Entity or Variable the fill was asked for.
    written: tuple[FilledVariable, ...]  # Formulas whose stored value was not exactly their result.


@dataclass(frozen=True)
class StateRow:
    """One Entity's feature values on one date: the latest version of each feature stamped by then."""
    entity_id: str
    entity: str
    date: str
    values: dict[str, object]  # Feature key → value as of the date.
    periods: dict[str, list]  # Labels of the keys whose value is a row.
    stamps: dict[str, str]  # Feature key → the as_of of the version in use: when that feature last changed.


@dataclass(frozen=True)
class Passage:
    source_id: str
    ordinal: int
    start_byte: int
    end_byte: int


@dataclass(frozen=True)
class DocumentContext:
    source_id: str
    title: str
    summary: str
    author_id: str
    updated_at: str
    provenance: dict[str, object]

    @property
    def header(self) -> str:
        return f"{self.title}\n{self.summary}"


@dataclass(frozen=True)
class SourceSegment:
    source_id: str
    start_byte: int
    end_byte: int
    text: str
    document_context: DocumentContext | None = None
