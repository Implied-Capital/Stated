"""UTC cutoffs and evidence timestamps. Date-only evidence has no known instant."""

from datetime import UTC, date, datetime


def _today():
    return datetime.now(UTC).date().isoformat()


def _is_day(value: object) -> bool:
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _day(value: object, name: str) -> str:
    if _is_day(value):
        return value
    raise ValueError(f"{name} must be a date, like 2023-02-24")


def _source_time(attributes: dict) -> datetime | None:
    """The public instant in UTC. A captured page cannot be used before it was retrieved."""
    stamps = [attributes[k] for k in ("published", "retrieved_at") if k in attributes]
    times = []
    for stamp in stamps:
        if not isinstance(stamp, str):
            return None
        try:
            instant = datetime.fromisoformat(stamp)
            if instant.tzinfo is None:  # Includes date-only releases. Never assume midnight.
                return None
            times.append(instant.astimezone(UTC))
        except (ValueError, OverflowError):
            return None
    return max(times, default=None)
