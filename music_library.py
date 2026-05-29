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


def serialize_item(item) -> dict:
    """ITLibMediaItem -> track dict (the shape every tool returns).
    Defensive against None sub-objects (artist/album can be missing)."""
    artist = item.artist()
    album = item.album()
    total_ms = item.totalTime() or 0
    return {
        "id": hex_id(item.persistentID()),
        "name": item.title() or "",
        "artist": (artist.name() if artist else "") or "",
        "album": (album.title() if album else "") or "",
        "albumArtist": (album.albumArtist() if album else "") or "",
        "genre": item.genre() or "",
        "durationSeconds": int(total_ms / 1000),
        "rating": stars_from_rating100(item.rating()),
        "playCount": int(item.playCount() or 0),
        "lastPlayed": iso_from_nsdate(item.lastPlayedDate()),
        "year": int(item.year()) if item.year() else None,
    }


# ---------------------------------------------------------------------------
# Search / filter
# ---------------------------------------------------------------------------

_SEARCH_FIELDS = ("name", "artist", "album", "albumArtist", "genre")


def match_track(track: dict, query: Optional[str], field: Optional[str] = None) -> bool:
    """Case-insensitive substring match. `field` limits the search to one field;
    None searches across name/artist/album/albumArtist/genre. Empty/None query
    matches everything."""
    if not query:
        return True
    needle = query.lower()
    fields = (field,) if field else _SEARCH_FIELDS
    for f in fields:
        if needle in (track.get(f) or "").lower():
            return True
    return False
