"""Employer-date rules shared by crawls, browsing, and notifications.

India has used UTC+05:30 throughout the lifetime of these job postings. Keeping
that fixed offset here also works on Windows without an external timezone DB.
"""

import re
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone

INDIA = timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")


def calendar_date(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Date must be a real calendar date in YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Date must be a real calendar date in YYYY-MM-DD format.") from exc


def validate_since_date(value: str | None) -> None:
    if value is not None:
        calendar_date(value)


def instant(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Employer timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def yesterday(now: datetime | None = None) -> str:
    """Re-evaluate at the start of every automated run, never cache at import."""
    return ((now or now_utc()).astimezone(INDIA).date() - timedelta(days=1)).isoformat()


def _value(job, key):
    return job.get(key) if isinstance(job, Mapping) else getattr(job, key, None)


def employer_value(job, kind):
    """A known instant or a source calendar date; malformed legacy data is unknown."""
    try:
        value = _value(job, f"{kind}_at")
        if value:
            return instant(value)
        value = _value(job, f"{kind}_on")
        return calendar_date(value) if value else None
    except (ValueError, TypeError, AttributeError):
        return None


def _day(value):
    return value.astimezone(INDIA).date() if isinstance(value, datetime) else value


def _current(value, now):
    return value <= now if isinstance(value, datetime) else value <= now.astimezone(INDIA).date()


def classify(job, since_date: str | None, *, now: datetime | None = None) -> str:
    """Return matching, older, undated, or future. No cutoff preserves old behavior."""
    validate_since_date(since_date)
    if since_date is None:
        return "matching"
    now = now or now_utc()
    values = [v for kind in ("posted", "employer_updated")
              if (v := employer_value(job, kind)) is not None]
    if not values:
        return "undated"
    current = [v for v in values if _current(v, now)]
    if any(_day(v) >= calendar_date(since_date) for v in current):
        return "matching"
    return "older" if current else "future"


def activity_key(job, kind: str | None = None, *, now: datetime | None = None) -> float | None:
    """Sort instants exactly; date-only values sort at the start of their day.

    This ordering convention is never persisted as an employer timestamp.
    """
    now = now or now_utc()
    values = [employer_value(job, k) for k in ([kind] if kind else ["posted", "employer_updated"])]
    keys = [v.timestamp() if isinstance(v, datetime) else datetime.combine(v, time(), INDIA).timestamp()
            for v in values if v is not None and _current(v, now)]
    return max(keys) if keys else None


def employer_update_advanced(previous, current) -> bool:
    """Compare source updates, ignoring local fetch/content-change timestamps."""
    new, old = employer_value(current, "employer_updated"), employer_value(previous, "employer_updated")
    if new is None:
        return False
    if old is None:
        return True
    if isinstance(new, datetime) and isinstance(old, datetime):
        return new > old
    return _day(new) > _day(old)


def notification_key(job, since_date: str, *, applied: bool = False,
                     include_undated: bool = False, now: datetime | None = None):
    """Stable delivery key for the notification ledger, not a send operation.

    The sender must persist successful keys and retry pending deliveries. Date-only
    sources cannot distinguish multiple updates within the same calendar day.
    """
    validate_since_date(since_date)
    now = now or now_utc()
    if applied or since_date is None:
        return None
    category = classify(job, since_date, now=now)
    if category != "matching" and not (include_undated and category == "undated"):
        return None
    updated = employer_value(job, "employer_updated")
    version = updated.isoformat() if updated is not None and _current(updated, now) else "published"
    return (_value(job, "company"), _value(job, "job_id"), version)
