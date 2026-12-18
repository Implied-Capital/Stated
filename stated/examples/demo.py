"""Replay a small set of dated readings over the filing excerpts packaged with Stated."""

from copy import copy
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from ..utils.dates import _day
from ..features.disclosures import record_disclosure
from ..catalog.layer_writer import LayerWriter
from ..storage.store import RecordStore

EXAMPLE = Path(__file__).parents[1] / "samples" / "skyworks.json"
AUTHOR = "stated-example"

RULES = (
    " Use a count head and one dated member per counterparty. Link each member about this subject. "
    "Use a stable kind:ENTITY_ID key and a with link for an identified party. Check the issuer by CIK "
    "when available. For unresolved parties use a disclosure-specific key without a with link. Cite "
    "exact supporting passages. Use updates for changes and retirements. The count equals the number "
    "of standing members. With no disclosure and no prior reading give null. Preserve the latest "
    "supported state when a later filing is silent."
)


def define_disclosure(db, key, *, start, author_id):
    """Install one of the two example procedures in a fresh feature namespace."""
    _day(start, "start")
    templates = json.loads(EXAMPLE.read_bytes())["features"]
    if key not in templates:
        raise ValueError(f"Choose a disclosure from {sorted(templates)}")
    template = templates[key]
    db.define_feature(author_id=author_id, key=key, type="count", instructions=template["instructions"] + RULES)
    return db.schedule_feature(key, start=start, every=template["every"])


def _base(path, example, version):
    writer = LayerWriter(path, name="base", version=version, author_id=AUTHOR)
    for cik, (identity, name) in example["companies"].items():
        writer.entity(identity, name, {"cik": cik})
    subject = example["companies"][example["subject"]][0]
    citations = {}
    for key, document in example["documents"].items():
        attrs = document.copy()
        text = attrs.pop("excerpt")
        identity = str(uuid5(NAMESPACE_URL, attrs["url"] + "#" + sha256(text.encode()).hexdigest()))
        attrs.update(cik=example["subject"], attribution=example["attribution"])
        writer.source(identity, f"Skyworks {attrs['form']} excerpt, filed {attrs['published']}", text,
                      about=[subject], attributes=attrs)
        citations[key] = {"source_id": identity, "quote": text}
    _readings(writer._store, example, citations)
    writer.seal()


def _readings(builder, example, citations):
    """Replay in a private build database, with either excerpt or original filing locators."""
    subject = example["companies"][example["subject"]][0]
    for key, template in example["features"].items():
        define_disclosure(builder, key, author_id=AUTHOR, start=template["start"])
    dated = copy(builder)
    for row in example["readings"]:
        published = max(example["documents"][name]["published"] for name in row["evidence"])
        dated.as_of = published[:10]
        change = {"other_id": example["companies"][row["other"]][0], "attributes": row["attributes"],
                  "text": row["text"], "citations": [citations[name] for name in row["evidence"]]}
        record_disclosure(dated, row["feature"], subject, author_id=AUTHOR, text=row["text"], changes=[change])


def prepare(folder: Path) -> Path:
    """Keep the example separate from the configured workspace, including on repeat runs."""
    data = EXAMPLE.read_bytes()
    version = "demo-" + sha256(data + RULES.encode()).hexdigest()[:16]
    folder = folder.expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "skyworks.sqlite"
    if path.exists():
        with RecordStore(path, read_only=True) as existing:
            if [(layer.name, layer.version) for layer in existing.layers()] != [
                    ("demo", ""), ("base", version)]:
                raise ValueError(f"{path} is not this example. Choose another --folder.")
        return path
    with TemporaryDirectory(dir=folder) as directory:
        work = Path(directory)
        example = json.loads(data)
        _base(work / path.name, example, version)
        with RecordStore(work / path.name) as reader:
            reader.start_own_layer("demo")
        os.link(work / path.name, path)
    return path
