"""Read Stated's published features from a local copy of a release, without running a model."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
import json
import math
from pathlib import Path
import re
from uuid import UUID

from ..utils.dates import _day
from ..features import _check
from ..features.relationships import TOLERANCE


@dataclass(frozen=True)
class Release:
    key: str
    model: str
    through: str
    definitions: dict
    rows: list
    membership: list

    def summary(self) -> dict:
        """Count dates once per issuer, not once per line of business."""
        issuers = {row["cik"] for row in self.rows}
        return {"feature": self.key, "through": self.through, "companies": len(issuers), "values": len(self.rows),
                "unknown": sum(row["value"] is None for row in self.rows),
                "members": sum(len(row.get("members", [])) for row in self.rows),
                "without_membership": sorted(issuers - {entry["cik"] for entry in self.membership})}


def _cik(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9]{10}", value):
        raise ValueError("CIK must be a ten-digit string, including leading zeros")
    return value


def _instant(value):
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("timestamps need a time zone")
    return instant.astimezone(UTC)


def _parquet(path):
    try:
        import pyarrow.parquet as parquet
    except ImportError:
        raise RuntimeError("Reading values.parquet needs PyArrow; install the published extra or use a company JSON file") from None

    def normalize(value):
        if isinstance(value, date):
            return value.isoformat().replace("+00:00", "Z")
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, dict):
            return {field: normalize(item) for field, item in value.items()}
        return value

    with parquet.ParquetFile(path) as file:
        return [normalize(row) for batch in file.iter_batches() for row in batch.to_pylist()]


def _number(value, definition):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or definition["min"] is not None and value < definition["min"]
            or definition["max"] is not None and value > definition["max"]):
        raise ValueError(f"invalid value for {definition['key']}")


def _evidence(entries, day):
    if not isinstance(entries, list):
        raise ValueError("evidence must be a list")
    times = []
    for entry in entries:
        for field in ("accession", "document", "form", "source", "path", "quote"):
            if not isinstance(entry[field], str) or not entry[field].strip():
                raise ValueError(f"missing evidence {field}")
        accepted = _instant(entry["accepted"])
        if accepted.date().isoformat() > day:
            raise ValueError(f"{entry['accession']} was accepted after the reading date")
        times.append(accepted)
        start, end = entry["start_byte"], entry["end_byte"]
        if start is None and end is None:
            continue
        if type(start) is not int or type(end) is not int or start < 0 or end - start != len(entry["quote"].encode()):
            raise ValueError(f"invalid UTF-8 byte range in {entry['accession']}")
    return max(times, default=None)


def _validate(row, definition, definitions, previous):
    day = _day(row["date"], "reading date")
    _instant(row["written"])
    if "company" in row and (not isinstance(row["company"], str) or not row["company"].strip()):
        raise ValueError("invalid published company name")
    if "tickers" in row and (not isinstance(row["tickers"], list)
                             or any(not isinstance(t, str) or not t.strip() for t in row["tickers"])):
        raise ValueError("invalid published tickers")
    if row["definition"] != definition["id"]:
        raise ValueError("row names a different feature definition")
    if not isinstance(row["text"], str) or not row["text"].strip():
        raise ValueError("missing explanation")
    if row["period"] is not None and not isinstance(row["period"], str):
        raise ValueError("invalid observation period")
    if row["value"] is not None:
        _number(row["value"], definition)
        if not row["evidence"]:
            raise ValueError("a known value needs evidence")
    latest = _evidence(row["evidence"], day)
    if definition["key"] == "organic_revenue_growth":
        if row["basis"] is not None and row["basis"] not in definitions["organic_revenue_growth_basis"]["categories"]:
            raise ValueError("unknown growth basis")
    else:
        if day[5:] not in ("03-31", "06-30", "09-30", "12-31"):
            raise ValueError("business mix is read at quarter ends")
        members = {}
        for line in row["members"]:
            name = line["member"]
            if name in members or name not in definition["categories"]:
                raise ValueError(f"duplicate or unknown member {name!r}")
            since = _day(line["since"], "since")
            if since > day or (since < day and line != previous.get(name)):
                raise ValueError(f"member {name!r} does not match its since date")
            _number(line["value"], definition)
            instant = _evidence(line["evidence"], since)
            if not instant:
                raise ValueError(f"member {name!r} needs evidence")
            latest = max(latest, instant) if latest else instant
            members[name] = line
        if (bool(members) != (row["value"] is not None)
                or abs(sum(line["value"] for line in members.values()) - (row["value"] or 0)) > TOLERANCE):
            raise ValueError("business mix total does not match its members")
        previous.clear()
        previous.update(members)
    if latest != (_instant(row["available"]) if row["available"] is not None else None):
        raise ValueError("availability disagrees with the latest evidence")


def read_release(directory: str | Path, *, cik: str | None = None) -> Release:
    """Read one companies/<CIK>.json or the complete values.parquet, checking it against the release."""
    folder = Path(directory)

    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8"))

    location = str(folder)
    try:
        release = read("release.json")
        key = release["feature"]
        if key not in ("business_mix", "organic_revenue_growth"):
            raise ValueError(f"unsupported published feature {key!r}")
        first, through = _day(release["first"], "first"), _day(release["through"], "through")
        definitions = read("definition.json")
        expected = {key: "number"}
        if key == "organic_revenue_growth":
            expected[key + "_basis"] = "category"
        if definitions.keys() != expected.keys() or release["definitions"].keys() != expected.keys():
            raise ValueError("unexpected definitions")
        if len(set(release["definitions"].values())) != len(expected):
            raise ValueError("duplicate definition ID")
        for name, kind in expected.items():
            item = definitions[name]
            if (item["key"] != name or item["type"] != kind or item["id"] != release["definitions"][name]
                    or str(UUID(item["id"])) != item["id"]):
                raise ValueError(f"inconsistent definition for {name}")
            _instant(item["written_at"])
            _check(name, item["instructions"], kind, item["units"], item["min"], item["max"],
                   item["categories"], None, release["model"])
        membership = read("members.json")["members"]
        if not isinstance(membership, list):
            raise ValueError("invalid membership list")
        for entry in membership:
            _cik(entry["cik"])
        if cik is None:
            rows = _parquet(folder / "values.parquet")
        else:
            company = read(f"companies/{_cik(cik)}.json")
            if company["feature"] != key or company["cik"] != cik:
                raise ValueError("company file does not match the requested feature and CIK")
            rows = company["values"]
        if not isinstance(rows, list) or not rows:
            raise ValueError("empty or invalid release")
        prior, members = {}, {}
        for index, row in enumerate(rows, start=1):
            location = f"{key} row {index}"
            issuer, day = _cik(row["cik"]), _day(row["date"], "date")
            location += f" ({issuer}, {day})"
            if cik and issuer != cik:
                raise ValueError("unexpected issuer")
            if not first <= day <= through or day <= prior.get(issuer, ""):
                raise ValueError("reading date outside release, duplicated or out of order")
            _validate(row, definitions[key], definitions, members.setdefault(issuer, {}))
            prior[issuer] = day
        if cik is None and (len(rows) != release["values"] or len(prior) != release["companies"]):
            raise ValueError("company or value count does not match release.json")
        return Release(key, release["model"], through, definitions, rows, membership)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{location}: {error}") from None
