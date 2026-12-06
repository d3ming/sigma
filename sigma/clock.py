"""Pacific time, where Sigma dates everything: issues, episodes, Signals days and X posts. The host's clock is often UTC, a day
ahead every evening. A host without a time zone database stops here rather than guessing an offset."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")


def publication_day(value) -> str:
    """The Pacific day of a date or timestamp. A date alone is that date; a timestamp without an offset is UTC; text that is
    neither keeps its first ten characters."""
    raw = str(value or "")
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw[:10]
    if len(raw) <= 10:
        return moment.date().isoformat()
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(PACIFIC).date().isoformat()


def pacific_today() -> date:
    return datetime.now(PACIFIC).date()
