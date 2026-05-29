# Apple Music MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local MCP server that exposes macOS Music.app over HTTP(S) for playback control, library browsing/search, and ratings — modeled on `apple-reminders-mcp`.

**Architecture:** Hybrid backend. Reads (tracks, playlists, metadata) go through `iTunesLibrary.framework` (`ITLibrary`) — native, fast, snapshot-based. Playback and rating writes go through ScriptingBridge to `Music.app` (`com.apple.Music`), because `ITLibrary` is read-only. The two frameworks are joined by a canonical **16-char uppercase hex `persistentID`**: read it from `ITLibrary` (`format(int(item.persistentID()), '016X')`), and use it to locate the Music track for playback/rating. The HTTP transport, OAuth 2.1 shim, bearer auth, and HTTPS are copied verbatim from `apple-reminders-mcp` with `REMINDERS_*` → `MUSIC_*` renames.

**Tech Stack:** Python 3.10+, PyObjC (`pyobjc-framework-iTunesLibrary`, `pyobjc-framework-ScriptingBridge`, `pyobjc-framework-Foundation`), FastMCP (`mcp`), Starlette, Uvicorn, pytest.

**Reference files (read-only, do not modify):**
- `/Users/ravishchawla/HobbySpace/apple-reminders-mcp/server.py` — source of the transport/auth code to copy.
- `/Users/ravishchawla/HobbySpace/apple-reminders-mcp/com.user.apple-reminders-mcp.plist`, `.env.example`, `README.md`.

**Project root:** `/Users/ravishchawla/HobbySpace/apple-music-mcp` (already created, git-initialized, with a `.venv` that has all deps installed). All paths below are relative to this root unless absolute.

---

## Verified facts from the planning spike

These were confirmed against the live machine — rely on them:

- `import iTunesLibrary as IL` and `from ScriptingBridge import SBApplication` both work in the project `.venv`.
- `lib, err = IL.ITLibrary.alloc().initWithAPIVersion_error_("1.0", None)` returns a loaded library; `lib.allMediaItems()` returned 7145 items.
- `IL.ITLibMediaItemMediaKindSong` is the constant for music tracks; filter with `item.mediaKind() == IL.ITLibMediaItemMediaKindSong`.
- `item.persistentID()` is an integer-like (`OC_PythonLong`); `format(int(item.persistentID()), '016X')` yields e.g. `"21A94594CBC6561D"`.
- `ITLibMediaItem` has: `persistentID, title, rating, isRatingComputed, album, artist, genre, totalTime` (ms), `playCount, lastPlayedDate, year, mediaKind, comments, location`.
- `item.artist()` → `ITLibArtist` with `.name()`; `item.album()` → `ITLibAlbum` with `.title()` and `.albumArtist()`.
- `ITLibPlaylist` has: `persistentID, name, items, distinguishedKind, kind, isMaster`.
- ScriptingBridge: `music = SBApplication.applicationWithBundleIdentifier_("com.apple.Music")`; `music.isRunning()`, `music.playerState()` work without Music running.
- **GOTCHA:** When the Automation→Music TCC permission is NOT granted to the running process, ScriptingBridge calls like `music.sources()` return an **empty array silently** (no exception). The server must detect this and raise an actionable error rather than behaving as if the library is empty.
- Music ScriptingBridge `track.rating()` is on a **0–100** scale; stars = rating / 20.

**Additional facts confirmed by a deeper live ScriptingBridge probe (rely on these — they corrected initial assumptions):**

- `playerState()` returns a **fourCharCode int**, NOT 0–4. Decode to a 4-char string and map: `kPSS`=stopped, `kPSP`=playing, `kPSp`=paused, `kPSF`=fast-forwarding, `kPSR`=rewinding. (e.g. stopped = `1800426323`.)
- `songRepeat()` / `setSongRepeat_()` also use **fourCharCodes**: off=`'kRpO'`=`0x6B52704F`, one=`'kRp1'`=`0x6B527031`, all=`'kRpA'`=`0x6B527041`.
- The master Library playlist (all local tracks) is found by `playlist.specialKind() == 0x6B53704C` (`'kSpL'`). There is **no** `source.libraryPlaylist()` accessor. The `Music` playlist is `kSpZ` (`0x6B53705A`).
- The "loved" property was **renamed to `favorited`** in current Music.app: a real track responds to `setFavorited:` / `favorited`, NOT `setLoved:`. `disliked`/`setDisliked:` still exist. (The Task 7 `set_loved` selector-detection handles this; `setFavorited:` is the live winner.)
- `track.setRating_`, `track.playOnce_`, `shuffleEnabled()`/`setShuffleEnabled_`, `soundVolume()`/`setSoundVolume_` all confirmed present and working.
- **ID-seam gate pre-verified:** 40/40 sampled SB library tracks matched ITLibrary by 16-hex `persistentID`. The `NSPredicate.predicateWithFormat_("persistentID == %@", hexid)` lookup returns exactly 1 match for an SB-present track. ITLibrary (7145 items) is a superset of the SB scripting library (3690 tracks) because it includes Apple Music cloud tracks; `_find_track` returning None for such a track-id is **expected** and should surface as "Track not found", not treated as a bug.

---

## File Structure

```
apple-music-mcp/
  server.py                       # entry point: config, MCP app, transport/auth (copied), tool registration
  music_library.py                # ITLibrary read layer: load, serialize, search, lookup by id
  music_control.py                # ScriptingBridge layer: playback, rating writes, id→track resolution
  requirements.txt
  .env.example
  com.user.apple-music-mcp.plist
  README.md
  tests/
    test_serialization.py         # pure-function tests: hex id, rating mapping, ISO dates, track shape
    test_search.py                # search/filter logic against a fake item list
  docs/superpowers/specs/2026-05-29-apple-music-mcp-design.md   # (exists)
  docs/superpowers/plans/2026-05-29-apple-music-mcp.md          # (this file)
```

**Responsibility split:**
- `music_library.py` — everything read-only via `ITLibrary`. Pure-ish: takes/returns plain dicts. The serialization helpers (hex id, rating-to-stars, ISO date) live here and are unit-tested without Music running.
- `music_control.py` — everything that mutates state or controls the player via ScriptingBridge. Owns the `id → Music track` resolution and the Automation-permission check.
- `server.py` — config, the copied transport/auth/OAuth block, and the `@mcp.tool()` functions that delegate to the two modules.

This split keeps each file focused and lets the read layer be tested in isolation.

---

## Task 1: Project scaffold + dependencies

**Files:**
- Create: `requirements.txt`
- Create: `.gitignore`

- [ ] **Step 1: Write `requirements.txt`**

```
mcp>=1.2.0
uvicorn>=0.30.0
starlette>=0.37.0
python-dotenv>=1.0.0
# PyObjC bindings. ITLibrary backs all reads (fast, native, ~7k items in ms);
# ScriptingBridge drives Music.app for playback + rating writes.
pyobjc-framework-iTunesLibrary>=10.0
pyobjc-framework-ScriptingBridge>=10.0
pyobjc-framework-Cocoa>=10.0
```

- [ ] **Step 2: Write `.gitignore`**

```
.venv/
__pycache__/
*.pyc
.env
localhost+*.pem
```

- [ ] **Step 3: Verify the venv already satisfies requirements**

Run: `source .venv/bin/activate && pip install -q -r requirements.txt && python3 -c "import iTunesLibrary, ScriptingBridge, mcp; print('deps OK')"`
Expected: `deps OK`

- [ ] **Step 4: Commit**

```bash
git add requirements.txt .gitignore
git commit -m "chore: project scaffold and dependencies"
```

---

## Task 2: Serialization helpers (pure functions, TDD)

These are the testable core: hex id formatting, rating mapping, ISO dates, track-dict shape. No Music or ITLibrary needed.

**Files:**
- Create: `music_library.py`
- Test: `tests/test_serialization.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_serialization.py
from music_library import hex_id, stars_from_rating100, rating100_from_stars, iso_from_nsdate


def test_hex_id_pads_to_16_uppercase():
    assert hex_id(2425546379691972125) == "21A94594CBC6561D"
    assert hex_id(255) == "00000000000000FF"


def test_stars_from_rating100():
    assert stars_from_rating100(0) == 0
    assert stars_from_rating100(100) == 5
    assert stars_from_rating100(60) == 3
    assert stars_from_rating100(None) == 0


def test_rating100_from_stars():
    assert rating100_from_stars(0) == 0
    assert rating100_from_stars(5) == 100
    assert rating100_from_stars(3) == 60


def test_rating100_from_stars_rejects_out_of_range():
    import pytest
    with pytest.raises(ValueError):
        rating100_from_stars(6)
    with pytest.raises(ValueError):
        rating100_from_stars(-1)


def test_iso_from_nsdate_none():
    assert iso_from_nsdate(None) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_serialization.py -v`
Expected: FAIL — `ModuleNotFoundError` or `ImportError: cannot import name 'hex_id'`.

- [ ] **Step 3: Write minimal implementation**

```python
# music_library.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_serialization.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add music_library.py tests/test_serialization.py
git commit -m "feat: serialization helpers for music library (hex id, ratings, dates)"
```

---

## Task 3: Track serialization from ITLibrary items (TDD with a fake)

Serialize a media item to the track dict from the spec. Test against a fake object that mimics the `ITLibMediaItem` selector surface — no real library needed.

**Files:**
- Modify: `music_library.py`
- Test: `tests/test_serialization.py`

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_serialization.py
from music_library import serialize_item


class _FakeArtist:
    def __init__(self, name): self._n = name
    def name(self): return self._n


class _FakeAlbum:
    def __init__(self, title, album_artist): self._t, self._aa = title, album_artist
    def title(self): return self._t
    def albumArtist(self): return self._aa


class _FakeItem:
    def __init__(self):
        self._pid = 2425546379691972125
    def persistentID(self): return self._pid
    def title(self): return "Waat Laga Denge"
    def artist(self): return _FakeArtist("Vijay Deverakonda")
    def album(self): return _FakeAlbum("Liger", "Various")
    def genre(self): return "Bollywood"
    def totalTime(self): return 215000          # ms
    def rating(self): return 80
    def playCount(self): return 12
    def lastPlayedDate(self): return None
    def year(self): return 2022


def test_serialize_item_shape():
    d = serialize_item(_FakeItem())
    assert d["id"] == "21A94594CBC6561D"
    assert d["name"] == "Waat Laga Denge"
    assert d["artist"] == "Vijay Deverakonda"
    assert d["album"] == "Liger"
    assert d["albumArtist"] == "Various"
    assert d["genre"] == "Bollywood"
    assert d["durationSeconds"] == 215
    assert d["rating"] == 4
    assert d["playCount"] == 12
    assert d["lastPlayed"] is None
    assert d["year"] == 2022
```

- [ ] **Step 2: Run test to verify it fails**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_serialization.py::test_serialize_item_shape -v`
Expected: FAIL — `ImportError: cannot import name 'serialize_item'`.

- [ ] **Step 3: Write minimal implementation**

```python
# append to music_library.py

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_serialization.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add music_library.py tests/test_serialization.py
git commit -m "feat: serialize ITLibrary media items to track dicts"
```

---

## Task 4: Search / filter logic (TDD with fakes)

The substring search used by `search_library` and by `play`-by-name. Pure logic over a list of track dicts, testable without ITLibrary.

**Files:**
- Modify: `music_library.py`
- Test: `tests/test_search.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_search.py
from music_library import match_track


TRACK = {
    "id": "21A94594CBC6561D", "name": "Waat Laga Denge", "artist": "Vijay Deverakonda",
    "album": "Liger", "albumArtist": "Various", "genre": "Bollywood",
}


def test_match_track_substring_case_insensitive():
    assert match_track(TRACK, "waat") is True
    assert match_track(TRACK, "DEVERAKONDA") is True
    assert match_track(TRACK, "liger") is True
    assert match_track(TRACK, "techno") is False


def test_match_track_field_scoped():
    assert match_track(TRACK, "liger", field="album") is True
    assert match_track(TRACK, "liger", field="artist") is False


def test_match_track_empty_query_matches_all():
    assert match_track(TRACK, "") is True
    assert match_track(TRACK, None) is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_search.py -v`
Expected: FAIL — `ImportError: cannot import name 'match_track'`.

- [ ] **Step 3: Write minimal implementation**

```python
# append to music_library.py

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `source .venv/bin/activate && python3 -m pytest tests/test_search.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add music_library.py tests/test_search.py
git commit -m "feat: case-insensitive track search/filter"
```

---

## Task 5: ITLibrary access layer (live, manual verification)

Wire the read layer to a real `ITLibrary`. This needs the **Media & Apple Music** privacy permission (the planning spike confirmed it's already granted on this machine). Not unit-tested — verified with a manual script because it requires real OS state.

**Files:**
- Modify: `music_library.py`

- [ ] **Step 1: Add the library singleton + read functions**

```python
# append to music_library.py
import threading

import iTunesLibrary as IL

_lib = None
_lib_lock = threading.Lock()


def _get_library():
    """Lazy ITLibrary singleton. Raises an actionable error if Media access is
    denied. ITLibrary is a load-time snapshot; callers that need freshness call
    reload_library()."""
    global _lib
    with _lib_lock:
        if _lib is not None:
            return _lib
        lib, err = IL.ITLibrary.alloc().initWithAPIVersion_error_("1.0", None)
        if lib is None:
            raise RuntimeError(
                f"Could not open the Music library (error={err}). Grant access in "
                "System Settings > Privacy & Security > Media & Apple Music, then "
                "restart the server."
            )
        _lib = lib
        return lib


def reload_library() -> None:
    """Refresh the snapshot so newly added/changed tracks are visible."""
    lib = _get_library()
    lib.reloadData()


def _all_songs():
    """All music tracks (excludes videos, podcasts, etc.)."""
    lib = _get_library()
    return [it for it in lib.allMediaItems()
            if it.mediaKind() == IL.ITLibMediaItemMediaKindSong]


def get_all_tracks(limit=None) -> list[dict]:
    reload_library()
    out = []
    for it in _all_songs():
        out.append(serialize_item(it))
        if limit is not None and len(out) >= limit:
            break
    return out


def search_tracks(query=None, field=None, limit=None) -> list[dict]:
    reload_library()
    out = []
    for it in _all_songs():
        d = serialize_item(it)
        if match_track(d, query, field):
            out.append(d)
            if limit is not None and len(out) >= limit:
                break
    return out


def get_track_by_id(track_id: str) -> Optional[dict]:
    reload_library()
    target = track_id.upper()
    for it in _all_songs():
        if hex_id(it.persistentID()) == target:
            return serialize_item(it)
    return None


def get_playlists() -> list[dict]:
    """All playlists with id, name, track count, kind."""
    reload_library()
    lib = _get_library()
    out = []
    for p in lib.allPlaylists():
        items = p.items() or []
        out.append({
            "id": hex_id(p.persistentID()),
            "name": p.name() or "",
            "trackCount": len(items),
            "isMaster": bool(p.isMaster()),
        })
    return out


def get_playlist_tracks(playlist_name: str, limit=None) -> list[dict]:
    """Tracks in a named playlist (exact name match)."""
    reload_library()
    lib = _get_library()
    for p in lib.allPlaylists():
        if (p.name() or "") == playlist_name:
            out = []
            for it in (p.items() or []):
                if it.mediaKind() != IL.ITLibMediaItemMediaKindSong:
                    continue
                out.append(serialize_item(it))
                if limit is not None and len(out) >= limit:
                    break
            return out
    raise RuntimeError(f"Playlist not found: {playlist_name}")
```

- [ ] **Step 2: Manually verify against the real library**

Run:
```bash
source .venv/bin/activate && python3 -c "
import music_library as m
print('tracks:', len(m.get_all_tracks(limit=5)))
print('sample:', m.get_all_tracks(limit=1))
print('playlists:', m.get_playlists()[:3])
hits = m.search_tracks(query='the', limit=3)
print('search hits:', [t['name'] for t in hits])
print('by id:', m.get_track_by_id(hits[0]['id'])['name'] if hits else 'n/a')
"
```
Expected: prints a sample track dict matching the spec shape, a few playlists, search hits, and a successful by-id lookup. If it raises the "Media & Apple Music" error, grant the permission in System Settings and re-run.

- [ ] **Step 3: Commit**

```bash
git add music_library.py
git commit -m "feat: ITLibrary read layer (tracks, search, playlists, by-id)"
```

---

## Task 6: ScriptingBridge control layer — connection + permission check

The write/playback side. First, the connection and the silent-empty-permission gotcha. Manual verification (needs Music + Automation permission).

**Files:**
- Create: `music_control.py`

- [ ] **Step 1: Write the control-layer foundation**

```python
# music_control.py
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
        # launchInBackground avoids stealing focus; falls back to plain run.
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
```

- [ ] **Step 2: Manually verify the connection + permission detection**

Run:
```bash
source .venv/bin/activate && python3 -c "
import music_control as c
app = c._ensure_ready()
print('running:', app.isRunning(), 'sources:', len(app.sources()))
"
```
Expected: If Automation permission is granted, prints `running: True sources: 1` (or more). If not granted, raises the actionable Automation error — in that case grant the permission and re-run until it succeeds. **This step is the gate: do not proceed to Task 7 until `sources` is non-zero.**

- [ ] **Step 3: Commit**

```bash
git add music_control.py
git commit -m "feat: ScriptingBridge connection + Automation permission check"
```

---

## Task 7: Track resolution + rating writes (the id seam)

Locate a Music track by canonical hex id, then set its rating / loved state. This is the round-trip the design hinges on.

**Files:**
- Modify: `music_control.py`

- [ ] **Step 1: Add track lookup and rating writers**

```python
# append to music_control.py

_KSPL = 0x6B53704C  # 'kSpL' — the master Library playlist (every local track)


def _library_playlist(app):
    """The master Library playlist (every track), identified by its specialKind
    'kSpL'. Falls back to the largest playlist if not found. (There is no
    source.libraryPlaylist() accessor — confirmed by live probe.)"""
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
    """Locate a Music track by canonical 16-hex persistentID. Uses an
    NSPredicate filter on the library playlist's tracks (fast, no Python loop
    over the whole library)."""
    from Foundation import NSPredicate
    target = track_id.upper()
    lp = _library_playlist(app)
    pred = NSPredicate.predicateWithFormat_("persistentID == %@", target)
    matches = lp.tracks().filteredArrayUsingPredicate_(pred)
    if matches and len(matches):
        return matches[0]
    return None


def _current_track(app):
    t = app.currentTrack()
    # currentTrack() returns a proxy even when nothing plays; guard via existence.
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
    return {"id": t.persistentID(), "name": t.name(), "rating": stars}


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
    return {"id": t.persistentID(), "name": t.name(), "loved": state}
```

- [ ] **Step 2: Manually verify the round-trip (non-destructive read-back)**

Run:
```bash
source .venv/bin/activate && python3 -c "
import music_control as c, music_library as m
app = c._ensure_ready()
sample = m.get_all_tracks(limit=1)[0]
print('ITLib track:', sample['name'], sample['id'])
t = c._find_track(app, sample['id'])
print('SB match:', (t.name() if t else None), '| persistentID:', (t.persistentID() if t else None))
assert t is not None, 'ROUND-TRIP FAILED: no Music track matched the ITLibrary hex id'
print('ROUND-TRIP OK')
"
```
Expected: `SB match:` prints the same track name, and `ROUND-TRIP OK`. **If this fails, stop** — the hex-id matching assumption is wrong and the resolution strategy in `_find_track` must be revisited (e.g. iterate and compare, or use `databaseID`) before continuing.

- [ ] **Step 3: Commit**

```bash
git add music_control.py
git commit -m "feat: track resolution by hex id + rating/loved writes"
```

---

## Task 8: Playback transport + now-playing

**Files:**
- Modify: `music_control.py`

- [ ] **Step 1: Add transport + now-playing functions**

```python
# append to music_control.py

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
            "id": t.persistentID(),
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
    lp = _library_playlist(app)
    for s in (app.sources() or []):
        for p in (s.playlists() or []):
            if (p.name() or "") == name:
                p.playOnce_(True)
                return now_playing()
    raise RuntimeError(f"Playlist not found: {name}")
```

- [ ] **Step 2: Manually verify transport (will start/stop audio briefly)**

Run:
```bash
source .venv/bin/activate && python3 -c "
import music_control as c
print('before:', c.now_playing()['state'])
print('play_pause ->', c.play_pause()['state'])
import time; time.sleep(1)
print('now:', c.now_playing())
print('vol ->', c.set_volume(40))
print('pause ->', c.pause()['state'])
"
```
Expected: state toggles to `playing`, `now_playing` shows a track dict, volume reads back ~40, then `paused`. Audio may play for ~1s.

- [ ] **Step 3: Commit**

```bash
git add music_control.py
git commit -m "feat: playback transport, now-playing, volume, shuffle/repeat, play by id/playlist"
```

---

## Task 9: server.py — copy transport/auth from Reminders, rename to MUSIC_*

Reuse the entire HTTP/OAuth/auth machinery from `apple-reminders-mcp/server.py`. Copy it, then strip the EventKit parts and rename env vars.

**Files:**
- Create: `server.py`

- [ ] **Step 1: Copy the Reminders server as a starting point**

```bash
cp /Users/ravishchawla/HobbySpace/apple-reminders-mcp/server.py server.py
```

- [ ] **Step 2: Delete the EventKit-specific code from `server.py`**

Remove these regions entirely (they're replaced by the music modules):
- The EventKit imports (`from EventKit import ...`, `from Foundation import NSCalendar, NSDate, NSDateComponents, NSRunLoop`).
- The entire `--- EventKit helpers ---` section through the end of `_delete()` (everything from `_store` down to and including `def _delete`).
- All eight `@mcp.tool()` functions (`list_lists` through `move_reminder`).
- The `_CLEAR` sentinel.

Keep: the module docstring (rewrite for Music), the `--- Configuration ---` block, the `--- HTTP transport + auth ---` / OAuth shim / middleware / `build_app()` / `__main__` blocks.

- [ ] **Step 3: Rename env vars and identifiers**

Run (rewrites `REMINDERS_` → `MUSIC_` and the default port):
```bash
sed -i '' 's/REMINDERS_/MUSIC_/g' server.py
sed -i '' 's/8765/8766/g' server.py
sed -i '' 's/apple-reminders/apple-music/g' server.py
sed -i '' 's/apple_reminders/apple_music/g' server.py
```

Then update the docstring at the top of `server.py` to describe the Music server (replace the Reminders-specific tool list with the Music tools, and replace the EventKit/JXA paragraph with: "Reads go through iTunesLibrary.framework; playback and rating writes go through ScriptingBridge to Music.app.").

- [ ] **Step 4: Update the FastMCP server name and add the module imports**

Change the FastMCP construction line to:
```python
mcp = FastMCP("apple-music", transport_security=_transport_security)
```

Add near the top (after the dotenv block):
```python
import music_library as lib
import music_control as ctl
```

- [ ] **Step 5: Verify the server imports and starts (no tools yet)**

Run: `source .venv/bin/activate && MUSIC_HOST=127.0.0.1 MUSIC_PORT=8766 python3 -c "import server; print('server module OK')"`
Expected: `server module OK` (no EventKit references, no NameErrors).

- [ ] **Step 6: Commit**

```bash
git add server.py
git commit -m "feat: HTTP transport + OAuth shim copied from reminders, renamed MUSIC_*"
```

---

## Task 10: Register the 15 MCP tools in server.py

Add the `@mcp.tool()` functions that delegate to `music_library` / `music_control`.

**Files:**
- Modify: `server.py`

- [ ] **Step 1: Add the tool definitions** (insert where the Reminders tools used to be)

```python
# --- Library (read) tools ---

@mcp.tool()
def list_playlists() -> list[dict]:
    """List every playlist with id, name, trackCount, isMaster."""
    return lib.get_playlists()


@mcp.tool()
def search_library(query: str, field: Optional[str] = None, limit: Optional[int] = 50) -> list[dict]:
    """Search the library. `query` is a case-insensitive substring. `field`
    optionally limits the match to one of name/artist/album/albumArtist/genre.
    Returns track objects."""
    return lib.search_tracks(query=query, field=field, limit=limit)


@mcp.tool()
def list_tracks(playlist: Optional[str] = None, limit: Optional[int] = 100) -> list[dict]:
    """List tracks. With `playlist`, lists that named playlist's tracks;
    otherwise the whole library (capped by `limit`)."""
    if playlist:
        return lib.get_playlist_tracks(playlist, limit=limit)
    return lib.get_all_tracks(limit=limit)


@mcp.tool()
def get_track(id: str) -> Optional[dict]:
    """Fetch one track by its id (16-char hex persistentID). Null if not found."""
    return lib.get_track_by_id(id)


# --- Playback tools ---

@mcp.tool()
def now_playing() -> dict:
    """Current track, player state (stopped/playing/paused), and position in seconds."""
    return ctl.now_playing()


@mcp.tool()
def play(id: Optional[str] = None, name: Optional[str] = None,
         playlist: Optional[str] = None) -> dict:
    """Start playback. Provide exactly one of: `id` (exact track), `name`
    (fuzzy: plays the top library search hit), or `playlist` (by name).
    With none, resumes the current track."""
    if id:
        return ctl.play_by_id(id)
    if playlist:
        return ctl.play_playlist(playlist)
    if name:
        hits = lib.search_tracks(query=name, limit=1)
        if not hits:
            raise RuntimeError(f"No track matched: {name}")
        return ctl.play_by_id(hits[0]["id"])
    return ctl.play_pause()


@mcp.tool()
def pause() -> dict:
    """Pause playback."""
    return ctl.pause()


@mcp.tool()
def play_pause() -> dict:
    """Toggle play/pause."""
    return ctl.play_pause()


@mcp.tool()
def next_track() -> dict:
    """Skip to the next track."""
    return ctl.next_track()


@mcp.tool()
def previous_track() -> dict:
    """Go to the previous track."""
    return ctl.previous_track()


@mcp.tool()
def set_volume(level: int) -> dict:
    """Set the player volume (0-100)."""
    return ctl.set_volume(level)


@mcp.tool()
def set_shuffle(enabled: bool) -> dict:
    """Enable or disable shuffle."""
    return ctl.set_shuffle(enabled)


@mcp.tool()
def set_repeat(mode: str) -> dict:
    """Set repeat mode: 'off', 'one', or 'all'."""
    return ctl.set_repeat(mode)


# --- Rating tools ---

@mcp.tool()
def set_rating(stars: int, id: Optional[str] = None) -> dict:
    """Set a 0-5 star rating. `id` defaults to the currently playing track."""
    return ctl.set_rating(id, stars)


@mcp.tool()
def set_loved(state: str, id: Optional[str] = None) -> dict:
    """Set love state: 'loved', 'disliked', or 'none'. `id` defaults to the
    currently playing track."""
    return ctl.set_loved(id, state)
```

- [ ] **Step 2: Ensure `Optional` is imported**

Confirm `from typing import Any, Optional` is present near the top of `server.py` (it was in the Reminders copy). If not, add it.

- [ ] **Step 3: Verify all 15 tools register**

Run:
```bash
source .venv/bin/activate && python3 -c "
import asyncio, server
tools = asyncio.run(server.mcp.list_tools())
names = sorted(t.name for t in tools)
print(len(names), names)
assert len(names) == 15, f'expected 15 tools, got {len(names)}'
print('15 tools OK')
"
```
Expected: `15 [...]` then `15 tools OK`. (If `list_tools()` isn't directly awaitable in the installed mcp version, instead assert on the registered tool count via the FastMCP tool manager; the goal is simply to confirm 15 tools are present.)

- [ ] **Step 4: Commit**

```bash
git add server.py
git commit -m "feat: register 15 MCP tools (library, playback, ratings)"
```

---

## Task 11: End-to-end smoke test over HTTP

Run the server and confirm a real MCP client path works (mirrors Reminders' `list_lists` smoke test with `list_playlists`).

**Files:** none (verification only)

- [ ] **Step 1: Start the server (loopback, no auth)**

Run (in a background shell):
```bash
source .venv/bin/activate && MUSIC_HOST=127.0.0.1 MUSIC_PORT=8766 python3 server.py
```
Expected stdout: `Apple Music MCP listening on http://127.0.0.1:8766` and the `/mcp` + `/health` lines.

- [ ] **Step 2: Health check**

Run: `curl -s http://127.0.0.1:8766/health`
Expected: `ok`

- [ ] **Step 3: Call `list_playlists` over MCP**

Run:
```bash
source .venv/bin/activate && python3 - <<'PY'
import asyncio
from mcp.client.streamable_http import streamablehttp_client
from mcp import ClientSession

async def main():
    async with streamablehttp_client("http://127.0.0.1:8766/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            print("tool count:", len(tools.tools))
            res = await s.call_tool("list_playlists", {})
            print("list_playlists ok:", str(res.content)[:200])

asyncio.run(main())
PY
```
Expected: `tool count: 15` and a non-empty `list_playlists` result.

- [ ] **Step 4: Stop the server** (Ctrl-C / kill the background shell).

- [ ] **Step 5: Commit** (nothing to commit unless fixes were made.)

---

## Task 12: Packaging — .env.example, plist, README

**Files:**
- Create: `.env.example`
- Create: `com.user.apple-music-mcp.plist`
- Create: `README.md`

- [ ] **Step 1: Create `.env.example`**

```bash
sed 's/REMINDERS_/MUSIC_/g; s/8765/8766/g; s/apple-reminders/apple-music/g' \
  /Users/ravishchawla/HobbySpace/apple-reminders-mcp/.env.example > .env.example
```
Then open `.env.example` and confirm the wording reads sensibly for Music (the comments are generic; only identifiers changed).

- [ ] **Step 2: Create the launchd plist**

```bash
sed 's/REMINDERS_/MUSIC_/g; s/8765/8766/g; s/apple-reminders/apple-music/g' \
  /Users/ravishchawla/HobbySpace/apple-reminders-mcp/com.user.apple-reminders-mcp.plist \
  > com.user.apple-music-mcp.plist
```

- [ ] **Step 3: Write `README.md`**

Write a README mirroring the Reminders one, with these Music-specific differences:
- Title/intro: native Music.app control via MCP; contrast with the browser-automation `apple-music` skill (this one is local, fast, no credentials).
- **Tools table:** the 15 tools from Task 10 with one-line descriptions.
- **Track object shape:** the dict from Task 3.
- **Two permissions** required (vs Reminders' one): **Media & Apple Music** (ITLibrary reads) and **Automation → Music** (ScriptingBridge). Call out the silent-empty-array failure mode if Automation is missing.
- Default port **8766**.
- Keep the auth-model, quick-start (OAuth/HTTPS/mkcert), tunnel, launchd, and troubleshooting sections, adjusted for `MUSIC_*` and the two-permission setup.

- [ ] **Step 4: Verify the plist is valid**

Run: `plutil -lint com.user.apple-music-mcp.plist`
Expected: `com.user.apple-music-mcp.plist: OK`

- [ ] **Step 5: Commit**

```bash
git add .env.example com.user.apple-music-mcp.plist README.md
git commit -m "docs: env example, launchd plist, README"
```

---

## Task 13: Full test suite green + final review

**Files:** none (verification)

- [ ] **Step 1: Run the unit suite**

Run: `source .venv/bin/activate && python3 -m pytest -v`
Expected: all tests in `tests/test_serialization.py` and `tests/test_search.py` PASS.

- [ ] **Step 2: Confirm the tool count one more time** (guards against a tool dropped during edits)

Run: `source .venv/bin/activate && python3 -c "import asyncio, server; print(len(asyncio.run(server.mcp.list_tools())))"`
Expected: `15`

- [ ] **Step 3: Final commit if needed**

```bash
git add -A && git commit -m "test: full suite green" || echo "nothing to commit"
```

---

## Self-Review notes (from plan author)

- **Spec coverage:** All 15 tools from the spec are implemented (Tasks 5/7/8 logic, Task 10 registration). Read layer = Task 5; playback = Task 8; ratings = Task 7. Transport/OAuth reuse = Task 9. Permissions handling = Tasks 5 (Media) + 6 (Automation). Track shape = Task 3. Out-of-scope items (playlist editing, metadata beyond ratings, MusicKit) are correctly absent.
- **The id seam** (spec's central risk) is gated explicitly in Task 7 Step 2 with a stop condition.
- **Known open items the implementer must watch:**
  - `set_repeat`'s `setSongRepeat_` enum values (`off/one/all`) and `set_shuffle`'s `setShuffleEnabled_` — verify against the live app in Task 8; if the selector differs, adjust. (The transport selectors `playpause`, `nextTrack`, `previousTrack`, `pause` are standard.)
  - `set_loved` selector detection (`setFavorited:` vs `setLoved:`) handles the Music-version rename; if neither responds, the loved write is a no-op — log it.
  - `_library_playlist`'s `libraryPlaylist()` accessor: if absent, the largest-playlist fallback covers it.
