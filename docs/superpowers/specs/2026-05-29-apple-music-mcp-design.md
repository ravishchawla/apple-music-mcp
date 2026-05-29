# Apple Music MCP Server — Design

**Date:** 2026-05-29
**Status:** Approved

## Summary

A Model Context Protocol server that exposes the macOS **Music.app** over HTTP(S),
modeled directly on the existing `apple-reminders-mcp`. It runs locally on the Mac and
gives MCP clients (Cowork / Claude Desktop, IDE plugins, custom agents) a clean,
programmatic interface for **playback control**, **library browsing/search**, and
**ratings** — without browser automation or sharing Apple ID credentials.

This is deliberately different from the third-party `apple-music` *skill* already
installed, which drives the music.apple.com web player via Playwright and an Apple ID
login. This server controls the native Music app directly: faster, no browser, no
credentials.

## Goals

- Playback control: play/pause/skip, now-playing, volume, shuffle/repeat, play a
  specific track/album/playlist by id or by name.
- Library browsing & search: fast enumeration and search of tracks and playlists with
  rich metadata.
- Ratings: set 0–5 star rating, set loved/disliked/neutral.
- Reuse the Reminders server's HTTP transport, OAuth 2.1 shim, bearer auth, HTTPS, and
  launchd setup verbatim (renamed `MUSIC_*`).

## Non-goals (YAGNI)

- Playlist create / delete / rename / reorder, add/remove tracks.
- Metadata edits beyond ratings (name, artist, album, genre, comments).
- Apple Music cloud catalog / MusicKit / streaming of items not in the library.

All addable later without disturbing this design.

## Architecture

Hybrid backend, split by capability:

| Capability | Backend | Why |
| --- | --- | --- |
| Reads (tracks, playlists, metadata) | `iTunesLibrary.framework` (`ITLibrary`) via PyObjC | Native, fast, snapshot-based. Avoids the Apple-Events-RPC slowness that forced the Reminders server off JXA. |
| Playback + rating writes | ScriptingBridge → `Music.app` (`com.apple.Music`) | `ITLibrary` is read-only. Anything that changes state must use the scripting interface. |

### The identifier seam

`ITLibrary` identifies a track by a numeric `persistentID` (`NSNumber`, unsigned 64-bit).
Music's scripting interface identifies a track by a **16-char uppercase hex** `persistentID`.
We canonicalize on the **hex string** as the `id` field exposed by every tool:

- Read path: format the `ITLibrary` numeric id as 16-char uppercase hex.
- Write/playback path: locate the Music track whose `persistentID` equals that hex string
  (via `SBElementArray.filteredArrayUsingPredicate_` or equivalent), then act on it.

**Risk / first step:** if hex-matching between the two frameworks is unreliable, the
play-by-id and rating paths break. The implementation MUST begin with a spike that
confirms a round-trip: read a track via `ITLibrary`, locate the same track via
ScriptingBridge by hex id, and read its rating back. Everything else depends on this.

### Snapshot freshness

`ITLibrary` is a load-time snapshot. Read tools call `reloadData()` (cheap) before
enumerating so newly added/changed tracks are visible.

## Tool surface (15 tools)

**Library (read — `ITLibrary`):**

| Tool | Description |
| --- | --- |
| `list_playlists` | All playlists: `id`, `name`, `trackCount`, `kind`. |
| `search_library` | Substring search across name/artist/album (+ optional field filter), `limit`. Returns track objects. |
| `list_tracks` | Enumerate tracks; optional `playlist` filter and `limit`. |
| `get_track` | One track by `id`. |

**Playback (ScriptingBridge):**

| Tool | Description |
| --- | --- |
| `now_playing` | Current track + player state + position (seconds). |
| `play` | Play by track `id`, or by `name` / `album` / `playlist` (resolved via search; fuzzy search-and-play). |
| `pause` | Pause playback. |
| `play_pause` | Toggle. |
| `next_track` | Skip forward. |
| `previous_track` | Skip back. |
| `set_volume` | 0–100. |
| `set_shuffle` | Enable/disable shuffle. |
| `set_repeat` | off / one / all. |

**Ratings (ScriptingBridge):**

| Tool | Description |
| --- | --- |
| `set_rating` | 0–5 stars (mapped to Music's internal 0–100 scale). By track `id`; defaults to current track. |
| `set_loved` | loved / disliked / neutral. By track `id`; defaults to current track. |

### Track object shape

```
id            16-char hex persistentID (canonical)
name          string
artist        string
album         string
albumArtist   string
genre         string
durationSeconds  number
rating        0–5 (Music's 0–100 internal value / 20)
loved         "loved" | "disliked" | "none"
playCount     number
lastPlayed    ISO 8601 (UTC) or null
year          number or null
```

`play`-by-name and `set_*`-without-id resolve through `search_library`; ambiguous
matches return the top hit and report what was chosen.

## Reused verbatim from `apple-reminders-mcp`

FastMCP streamable-HTTP transport, the entire OAuth 2.1 shim (DCR + auto-approve
`/authorize` + `/token`), `BearerAuthMiddleware`, `HealthMiddleware`, the host-allowlist /
DNS-rebinding handling, HTTPS via mkcert, the loopback safety guard, and the launchd
plist. Environment variables renamed `REMINDERS_*` → `MUSIC_*`; default port `8766`
(Reminders uses `8765`).

## Permissions & error handling

Two macOS privacy prompts on first run, each surfaced with a clear "grant in System
Settings" error on denial (mirroring `_get_store()` in the Reminders server):

- **Media & Apple Music** — required by `ITLibrary`.
- **Automation → Music** — required by ScriptingBridge.

Tool errors (track not found, no current track, Music not running) raise `RuntimeError`
with an actionable message. `play`-by-name with zero matches reports the query that found
nothing.

## Testing

- **Spike (gate):** `ITLibrary` ↔ ScriptingBridge hex-id round-trip, before any tool work.
- Unit-level: id hex formatting, rating 0–5 ↔ 0–100 mapping, ISO date conversion,
  search filtering — pure functions, testable without Music running.
- Integration (manual, documented): each tool against a live Music.app, plus the Cowork
  custom-connector handshake (`list_playlists` as the smoke test, mirroring Reminders'
  `list_lists`).

## File layout

Mirrors `apple-reminders-mcp/`:

```
apple-music-mcp/
  server.py
  requirements.txt
  .env.example
  com.user.apple-music-mcp.plist
  README.md
  docs/superpowers/specs/2026-05-29-apple-music-mcp-design.md
```
