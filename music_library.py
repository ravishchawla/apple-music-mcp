"""ITLibrary read layer for the Apple Music MCP server.

Everything read-only goes through here. ITLibrary is a native, fast, snapshot-
based view of the Music library (no Apple Events RPC, unlike ScriptingBridge),
so enumerating ~7k tracks takes milliseconds.

The serialization helpers at the top are pure functions, unit-tested without
Music running.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


def hex_id(persistent_id) -> str:
    """ITLibrary persistentID (a 64-bit int) -> 16-char uppercase hex string.
    This is the canonical `id` every tool exposes; it matches the persistentID
    Music.app's scripting interface uses, which is how the read layer and the
    control layer refer to the same track."""
    return format(int(persistent_id), "016X")


def stars_from_rating100(rating100: Optional[int]) -> int:
    """Music stores ratings 0-100; the UI shows 0-5 stars. Convert to stars."""
    if not rating100:
        return 0
    return round(int(rating100) / 20)


def rating100_from_stars(stars: int) -> int:
    """0-5 stars -> Music's 0-100 internal scale. Raises on out-of-range."""
    if stars < 0 or stars > 5:
        raise ValueError(f"stars must be 0-5, got {stars}")
    return int(stars) * 20


def iso_from_nsdate(d) -> Optional[str]:
    """NSDate -> ISO 8601 UTC string. None passes through.
    Matches the date format used by apple-reminders-mcp."""
    if d is None:
        return None
    ts = d.timeIntervalSince1970()
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None).isoformat() + "Z"
