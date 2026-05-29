"""ScriptingBridge control layer for the Apple Music MCP server.

ITLibrary is read-only, so anything that changes state — playback transport,
volume, ratings — goes through Music.app's scripting interface here.

Permission note: sending Apple Events to Music requires the Automation > Music
TCC permission. When it is NOT granted, ScriptingBridge calls return empty
results *silently* (no exception). We detect that and raise an actionable error.
"""
from __future__ import annotations

import threading
from typing import Optional

from ScriptingBridge import SBApplication

_BUNDLE = "com.apple.Music"
_app = None
_app_lock = threading.Lock()


def _canonical_id(sb_persistent_id) -> str:
    """Normalize a ScriptingBridge track persistentID to the canonical 16-char
    uppercase hex string used everywhere else (matches music_library.hex_id).
    ScriptingBridge already returns uppercase hex today, but normalize defensively
    so all tools speak one id vocabulary regardless of Music's formatting."""
    return format(int(str(sb_persistent_id), 16), "016X")


def _music():
    """Lazy SBApplication handle for Music.app."""
    global _app
    with _app_lock:
        if _app is None:
            _app = SBApplication.applicationWithBundleIdentifier_(_BUNDLE)
            if _app is None:
                raise RuntimeError("Could not connect to Music.app via ScriptingBridge.")
        return _app


def _ensure_ready():
    """Launch Music if needed and verify Apple Events actually work. Raises an
    actionable error on the silent-empty-permission failure mode."""
    app = _music()
    if not app.isRunning():
        # activate brings Music up; ScriptingBridge needs it running to return data.
        app.activate()
    sources = app.sources()
    if not sources or len(sources) == 0:
        raise RuntimeError(
            "Music.app returned no data. This usually means the Automation "
            "permission is not granted. Open System Settings > Privacy & "
            "Security > Automation, find the process running this server "
            "(your terminal or the launchd-launched python), and enable the "
            "'Music' checkbox. Then restart the server."
        )
    return app


# ---------------------------------------------------------------------------
# Track resolution and rating writes (Task 7)
# ---------------------------------------------------------------------------

_KSPL = 0x6B53704C  # 'kSpL' — the master Library playlist (every local track)


def _library_playlist(app):
    """The master Library playlist (every track), identified by its specialKind
    'kSpL'. Falls back to the largest playlist if not found. (There is no
    source.libraryPlaylist() accessor.)"""
    best = None
    for s in (app.sources() or []):
        for p in (s.playlists() or []):
            if p.respondsToSelector_(b"specialKind") and p.specialKind() == _KSPL:
                return p
            n = len(p.tracks() or [])
            if best is None or n > best[0]:
                best = (n, p)
    if best is None:
        raise RuntimeError("No playlists found in Music.")
    return best[1]


def _find_track(app, track_id: str):
    """Locate a Music track by canonical 16-hex persistentID via an NSPredicate
    filter on the library playlist's tracks (fast, no Python loop)."""
    from Foundation import NSPredicate
    target = track_id.upper()
    lp = _library_playlist(app)
    # Relies on Music returning persistentID as the same 16-char uppercase hex
    # ITLibrary produces (verified). _canonical_id normalizes the reverse direction.
    pred = NSPredicate.predicateWithFormat_("persistentID == %@", target)
    matches = lp.tracks().filteredArrayUsingPredicate_(pred)
    if matches and len(matches):
        return matches[0]
    return None


def _current_track(app):
    t = app.currentTrack()
    # currentTrack() returns a proxy even when nothing plays; guard via exists().
    if t is None or not t.exists():
        return None
    return t


def _resolve_track(app, track_id: Optional[str]):
    """Get the target track: by id if given, else the current track."""
    if track_id:
        t = _find_track(app, track_id)
        if t is None:
            raise RuntimeError(f"Track not found: {track_id}")
        return t
    t = _current_track(app)
    if t is None:
        raise RuntimeError("No track id given and nothing is currently playing.")
    return t


def set_rating(track_id: Optional[str], stars: int) -> dict:
    """Set 0-5 star rating (mapped to Music's 0-100). track_id defaults to the
    current track."""
    if stars < 0 or stars > 5:
        raise ValueError(f"stars must be 0-5, got {stars}")
    app = _ensure_ready()
    t = _resolve_track(app, track_id)
    t.setRating_(stars * 20)
    return {"id": _canonical_id(t.persistentID()), "name": t.name(), "rating": stars}


def set_loved(track_id: Optional[str], state: str) -> dict:
    """Set loved/disliked/neutral. `state` is 'loved' | 'disliked' | 'none'.
    The property name changed across Music versions (loved -> favorited), so
    detect which selector the track responds to."""
    if state not in ("loved", "disliked", "none"):
        raise ValueError("state must be 'loved', 'disliked', or 'none'")
    app = _ensure_ready()
    t = _resolve_track(app, track_id)
    loved = state == "loved"
    disliked = state == "disliked"
    if t.respondsToSelector_(b"setFavorited:"):
        t.setFavorited_(loved)
    elif t.respondsToSelector_(b"setLoved:"):
        t.setLoved_(loved)
    if t.respondsToSelector_(b"setDisliked:"):
        t.setDisliked_(disliked)
    return {"id": _canonical_id(t.persistentID()), "name": t.name(), "loved": state}


# ---------------------------------------------------------------------------
# Playback transport + now-playing (Task 8)
# ---------------------------------------------------------------------------

import struct

# playerState returns a fourCharCode int (NOT 0-4); decode and map by string.
_PLAYER_STATE = {
    "kPSS": "stopped", "kPSP": "playing", "kPSp": "paused",
    "kPSF": "fast-forwarding", "kPSR": "rewinding",
}


def _fourcc(n) -> str:
    """Decode a fourCharCode OSType int to its 4-char string (e.g. 'kPSP')."""
    try:
        return struct.pack(">I", int(n)).decode("mac_roman")
    except Exception:
        return ""


def now_playing() -> dict:
    """Current track + player state + position (seconds)."""
    app = _ensure_ready()
    state = _PLAYER_STATE.get(_fourcc(app.playerState()), "unknown")
    t = _current_track(app)
    if t is None:
        return {"state": state, "track": None, "positionSeconds": None}
    return {
        "state": state,
        "positionSeconds": int(app.playerPosition() or 0),
        "track": {
            "id": _canonical_id(t.persistentID()),
            "name": t.name(),
            "artist": t.artist(),
            "album": t.album(),
            "durationSeconds": int(t.duration() or 0),
            "rating": round(int(t.rating() or 0) / 20),
        },
    }


def pause() -> dict:
    app = _ensure_ready(); app.pause()
    return now_playing()


def play_pause() -> dict:
    app = _ensure_ready(); app.playpause()
    return now_playing()


def next_track() -> dict:
    app = _ensure_ready(); app.nextTrack()
    return now_playing()


def previous_track() -> dict:
    app = _ensure_ready(); app.previousTrack()
    return now_playing()


def set_volume(level: int) -> dict:
    if level < 0 or level > 100:
        raise ValueError("level must be 0-100")
    app = _ensure_ready(); app.setSoundVolume_(level)
    return {"volume": int(app.soundVolume())}


def set_shuffle(enabled: bool) -> dict:
    app = _ensure_ready(); app.setShuffleEnabled_(bool(enabled))
    return {"shuffle": bool(app.shuffleEnabled())}


# songRepeat uses fourCharCode OSTypes: 'kRpO' off, 'kRp1' one, 'kRpA' all.
_REPEAT = {"off": 0x6B52704F, "one": 0x6B527031, "all": 0x6B527041}


def set_repeat(mode: str) -> dict:
    if mode not in _REPEAT:
        raise ValueError("mode must be 'off', 'one', or 'all'")
    app = _ensure_ready()
    app.setSongRepeat_(_REPEAT[mode])
    return {"repeat": mode}


def play_by_id(track_id: str) -> dict:
    """Play a specific track by canonical hex id."""
    app = _ensure_ready()
    t = _find_track(app, track_id)
    if t is None:
        raise RuntimeError(f"Track not found: {track_id}")
    t.playOnce_(True)
    return now_playing()


def play_playlist(name: str) -> dict:
    """Play a named playlist from the start."""
    app = _ensure_ready()
    for s in (app.sources() or []):
        for p in (s.playlists() or []):
            if (p.name() or "") == name:
                p.playOnce_(True)
                return now_playing()
    raise RuntimeError(f"Playlist not found: {name}")
