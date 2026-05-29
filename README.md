# apple-music-mcp

A local Model Context Protocol server that exposes the native macOS Music.app over HTTP(S) — playback control, library browsing/search, ratings, and love state. Drop it into Claude Desktop, Cowork, an IDE plugin, or any MCP-aware agent and you get a clean, programmatic interface to your music without scraping the UI.

## Why this exists

There's no first-party Apple Music MCP. The `apple-music` **skill** (a separate Cowork/Claude Code plugin) can also control music, but it drives the **music.apple.com web player** via Playwright and requires an Apple ID login through a browser — it's a web automation layer. This server is different: it runs entirely locally, uses native macOS frameworks, never touches your credentials, and is fast enough to search a 7k-track library in milliseconds.

## Architecture

The backend is a hybrid:

- **Reads** (`list_playlists`, `search_library`, `list_tracks`, `get_track`) go through `iTunesLibrary.framework` (ITLibrary). This is the same framework the Music app itself uses internally — it opens the library database directly, which makes snapshot reads very fast (~7k tracks in milliseconds). ITLibrary includes Apple Music cloud tracks in its results.

- **Playback and writes** (`play`, `pause`, `next_track`, `set_volume`, `set_rating`, `set_loved`, etc.) go through **ScriptingBridge → Music.app**. This is the only way to actually drive playback or mutate a track record. Consequence: if a track appears in ITLibrary but is cloud-only (not downloaded and not present in Music's scripting library), `play` and `set_rating` will return a "Track not found" error for that track. Downloaded and local tracks work fine.

## Tools

| Tool | Description |
| --- | --- |
| `list_playlists` | List every playlist (id, name, trackCount, isMaster). |
| `search_library` | Case-insensitive substring search across name/artist/album/albumArtist/genre; optional field filter and limit. |
| `list_tracks` | List tracks in a named playlist, or the whole library (capped by limit). |
| `get_track` | Fetch one track by its 16-char hex persistentID. |
| `now_playing` | Current track, player state (stopped/playing/paused), and position in seconds. |
| `play` | Start playback by track id, by name (fuzzy top search hit), or by playlist name; resumes current track if no args. |
| `pause` | Pause playback. |
| `play_pause` | Toggle play/pause. |
| `next_track` | Skip to the next track. |
| `previous_track` | Go to the previous track. |
| `set_volume` | Set player volume (0–100). |
| `set_shuffle` | Enable or disable shuffle. |
| `set_repeat` | Set repeat mode: `off` / `one` / `all`. |
| `set_rating` | Set a 0–5 star rating (defaults to current track). |
| `set_loved` | Set love state: `loved` / `disliked` / `none` (defaults to current track). |

## Track object shape

Every track is serialized with:

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | 16-char hex persistentID |
| `name` | string | |
| `artist` | string | |
| `album` | string | |
| `albumArtist` | string | |
| `genre` | string | |
| `durationSeconds` | number | |
| `rating` | integer | 0–5 stars (Music stores 0–100 internally; the server normalizes to 0–5) |
| `playCount` | integer | |
| `lastPlayed` | string \| null | ISO 8601, or null if never played |
| `year` | integer | |

## Prerequisites

- macOS (Music.app ships with the OS).
- Python 3.10 or newer. The system Python at `/usr/bin/python3` may be too old — use Homebrew (`brew install python@3.12`), `pyenv`, or `uv`.
- **Two** macOS privacy permissions are required (unlike single-permission MCP servers):
  1. **Media & Apple Music** — required by `iTunesLibrary.framework` for library reads. macOS prompts automatically the first time the server starts; approve it in **System Settings → Privacy & Security → Media & Apple Music**.
  2. **Automation → Music** — required by ScriptingBridge for playback control and rating writes. Approve in **System Settings → Privacy & Security → Automation**, find the process running `python server.py`, and check the "Music" box.

> **Important:** if the Automation permission is missing, ScriptingBridge returns empty/silent results rather than an obvious error. The server detects this condition and raises an actionable error message directing you to grant the permission — but you will not see it until you attempt a playback or write operation.

## Auth model

Two independent mechanisms, both optional:

- **`MUSIC_API_KEY`** — static bearer token. Clients send `Authorization: Bearer <key>`. Fine for curl, custom scripts, and any MCP client that lets you add an Authorization header.
- **`MUSIC_OAUTH=1`** — OAuth 2.1 shim with Dynamic Client Registration. The server advertises RFC 9728 / RFC 8414 metadata, auto-approves `/authorize`, hands out tokens on `/token`. **Required for Claude Desktop / Cowork**, whose custom-connector UI only supports OAuth flows (no manual headers). It's a rubber stamp — the shim issues tokens to any caller who completes the dance.

You can enable both, either, or neither. If neither is set, the server runs unauthenticated, but the safety check refuses to bind to anything except loopback in that case.

Which one should you use:

| Client | Use |
| --- | --- |
| Claude Desktop / Cowork | `MUSIC_OAUTH=1` |
| `curl`, scripts, custom agents | `MUSIC_API_KEY=<key>` |
| Mixed | Set both |
| Localhost-only quick test | Neither |

## Quick start (Cowork / Claude Desktop — HTTPS + OAuth shim)

This is the path that works with Claude Desktop and Cowork. The server runs on `https://localhost:8766/mcp` with HTTPS via mkcert and the OAuth shim enabled, so Cowork's connector UI can complete its OAuth discovery dance.

```bash
# 1. Get the code and set up a virtualenv
git clone <your-repo-url> apple-music-mcp
cd apple-music-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Generate a locally-trusted TLS cert with mkcert
brew install mkcert nss
mkcert -install                       # installs a local CA into the system trust store
mkcert localhost 127.0.0.1 ::1        # produces localhost+2.pem and localhost+2-key.pem

# 3. Tell Electron / Node-based apps to trust the mkcert CA
#    (the macOS Keychain trust isn't enough — Node uses its own CA list)
launchctl setenv NODE_EXTRA_CA_CERTS "$(mkcert -CAROOT)/rootCA.pem"

# 4. Configure
cp .env.example .env
# Open .env and set:
#   MUSIC_OAUTH=1
#   MUSIC_SSL_KEYFILE=<absolute path>/localhost+2-key.pem
#   MUSIC_SSL_CERTFILE=<absolute path>/localhost+2.pem

# 5. Fully quit Claude / Cowork (cmd+Q — not just close the window) and reopen.

# 6. Run the server
python server.py
```

You should see:

```
Apple Music MCP listening on https://127.0.0.1:8766
  MCP endpoint: https://127.0.0.1:8766/mcp
  Health check: https://127.0.0.1:8766/health
  Auth:         OAuth shim (auto-approve; clients get a token via /authorize)
  Discovery:    https://127.0.0.1:8766/.well-known/oauth-protected-resource
```

Verify it's up:

```bash
curl https://localhost:8766/health
# → ok
```

Then in **Settings → Connectors → Add custom connector** in Claude Desktop / Cowork:

- URL: `https://localhost:8766/mcp`
- Save and enable.

Cowork will hit `/.well-known/oauth-protected-resource`, register, walk through `/authorize` and `/token`, then call `/mcp` with the issued bearer token — all automatic. The 15 tools should show up under the connector. Try `now_playing` or `list_playlists` to confirm.

## Quick start (with auth, for clients that support bearer tokens)

```bash
# Steps 1 and 2 same as above.

# 3. Generate an API key and save it
cp .env.example .env
python3 -c 'import secrets; print("MUSIC_API_KEY=" + secrets.token_urlsafe(32))' >> .env
# (delete the placeholder line in .env)
# Also set MUSIC_SSL_KEYFILE and MUSIC_SSL_CERTFILE as above.

# 4. Run
python server.py
```

Client config: URL as above, plus an `Authorization: Bearer <key>` header.

## Quick start (public tunnel)

If you need access from off-Mac (e.g. a CI runner, a different machine, a remote agent), use Cloudflare Tunnel — it gives you a stable HTTPS URL without you owning a cert.

```bash
brew install cloudflared
cloudflared tunnel --url http://127.0.0.1:8766
```

It prints `https://<random>.trycloudflare.com`. Run the server in HTTP mode (no SSL env vars), with `MUSIC_API_KEY` set **and `MUSIC_ALLOWED_HOSTS=*`**, then point your client at `https://<random>.trycloudflare.com/mcp` with the bearer token. The tunnel terminates TLS for you and the token gates access.

> **Why `MUSIC_ALLOWED_HOSTS=*`:** FastMCP's DNS-rebinding-protection middleware rejects any `Host:` header that isn't a localhost variant (HTTP 421 `Invalid Host header`), so requests arriving via the tunnel get blocked before reaching any tool. Disabling the check is safe here because the `/mcp` endpoint is still gated by the bearer token. For a named tunnel with a stable hostname, set `MUSIC_ALLOWED_HOSTS=mcp.your-domain.com` instead of `*`.

For long-lived setups, use a named tunnel on your own domain and put Cloudflare Access OAuth in front of it.

## Running it 24/7 (launchd)

If you want the server up whenever you're logged in, the repo includes `com.user.apple-music-mcp.plist`. Edit the paths to match your setup, then:

```bash
cp com.user.apple-music-mcp.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.user.apple-music-mcp.plist
```

Logs go to `/tmp/apple-music-mcp.log` by default. To stop and unload:

```bash
launchctl unload ~/Library/LaunchAgents/com.user.apple-music-mcp.plist
```

## Security notes

- **Loopback-only is the right default.** Anything on your Mac can reach localhost — including web pages, in theory, via JS fetch. CORS isn't configured to allow cross-origin browser requests, so a random tab can't query your library. But any native process running as your user can.
- **The token is the only thing gating access when you expose this off-Mac.** Treat it like a password. Long, random, stored in `.env`, never committed.
- **`set_rating` and `set_loved` are write operations on your library.** If you're worried about an agent going off the rails, remove the `@mcp.tool()` decorator from those functions in `server.py` to hide them from clients.
- **No rate limiting, no audit logging, no per-tool scoping.** Single-user, single-trust-boundary design. Add a reverse proxy if you need more.

## Troubleshooting

**ScriptingBridge calls fail silently / playback tools return empty results.**
The Automation permission for Music.app is missing. Open **System Settings → Privacy & Security → Automation**, find the process running `python server.py`, and check the "Music" box. If you launched via launchd, the process may be listed under the Python binary path rather than a friendly name.

**"Not authorized to send Apple events to Music." error.**
Same root cause as above — the first-time Automation permission prompt was denied. Fix it in **System Settings → Privacy & Security → Automation**.

**Library reads return no tracks (list_tracks, search_library return empty).**
The Media & Apple Music permission is missing. Open **System Settings → Privacy & Security → Media & Apple Music** and grant access to the Python process.

**`play` or `set_rating` returns "Track not found" for a track that shows up in search.**
The track is cloud-only (not downloaded to this Mac). ITLibrary (used for reads) includes cloud tracks; ScriptingBridge (used for playback and writes) only sees tracks that are present in Music's scripting library. Download the track in Music.app first, or use `play` with a playlist name to let Music handle the streaming itself.

**`curl: (60) SSL certificate problem: self signed certificate`**
You ran the server with `mkcert`-generated certs, but the CA isn't trusted. Make sure you ran `mkcert -install` and restarted your terminal. For `curl`, you can also pass `--cacert "$(mkcert -CAROOT)/rootCA.pem"` to test.

**Cowork connector shows "0 tools" or fails to handshake.**
Confirm the URL has the `/mcp` path (not just root) and the scheme matches what you're serving (`https://` if SSL files are set, `http://` otherwise). Check the server logs for what request actually came in.

**`HTTP 421 Invalid Host header` from `/mcp` (only when going through a tunnel / proxy).**
FastMCP's DNS-rebinding-protection middleware allows only localhost `Host:` headers by default. The tunnel sends the public hostname, which gets rejected. Set `MUSIC_ALLOWED_HOSTS=*` to disable the check (safe because bearer auth still gates `/mcp`), or `MUSIC_ALLOWED_HOSTS=mcp.your-domain.com` to allow a specific hostname.

**MCP client fails to connect to localhost (`httpx.ConnectError` / proxy errors).**
If your shell or system has an HTTP proxy configured (e.g. `HTTP_PROXY` or `HTTPS_PROXY` env vars, or a system-level proxy in Network settings), the MCP client library may route localhost connections through the proxy, which then fails to reach a loopback address. `curl` often works anyway because it handles `NO_PROXY` differently. Fix: set `NO_PROXY=127.0.0.1,localhost` in your environment (or in the `.env` file) so that loopback traffic bypasses the proxy entirely. Alternatively, disable the proxy for local development.

**`SystemExit: MUSIC_HOST is '0.0.0.0' (not localhost) but MUSIC_API_KEY is unset.`**
The safety check working as designed. Either bind to `127.0.0.1`, or set an API key.

**`SystemExit: Set both MUSIC_SSL_KEYFILE and MUSIC_SSL_CERTFILE, or neither.`**
You set one but not the other. Set both for HTTPS, or unset both for HTTP.

## License

MIT. Take it, ship it, modify it.
