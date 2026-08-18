"""Time helpers: store UTC internally, display in Asia/Kolkata (IST)."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse(value):
    if value is None:
        return None
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def to_ist(value, fmt: str = "%Y-%m-%d %H:%M:%S %Z"):
    """UTC/ISO -> human IST string, e.g. '2026-06-01 05:30:00 IST'."""
    dt = _parse(value)
    return dt.astimezone(IST).strftime(fmt) if dt else None


def to_ist_iso(value):
    """UTC/ISO -> IST ISO-8601 string with +05:30 offset."""
    dt = _parse(value)
    return dt.astimezone(IST).isoformat() if dt else None
