#!/usr/bin/env python3
"""
Apple Music MCP Server (HTTP transport)

A Model Context Protocol server that exposes macOS Music.app to MCP clients
(Claude Desktop / Cowork, IDE plugins, custom agents) over HTTP with
bearer-token / OAuth auth.

Reads go through iTunesLibrary.framework (fast, native); playback and rating
writes go through ScriptingBridge to Music.app.

Tools exposed:
  - list_playlists
  - search_library
  - list_tracks
  - get_track
  - now_playing
  - play
  - pause
  - play_pause
  - next_track
  - previous_track
  - set_volume
  - set_shuffle
  - set_repeat
  - set_rating
  - set_loved

Environment variables:
  MUSIC_API_KEY      (optional) Bearer token clients must send. If unset,
                     and OAuth is also disabled, the server runs without
                     authentication; in that case it refuses to bind to
                     anything other than localhost.
  MUSIC_OAUTH        (optional) Set to 1/true to enable an OAuth 2.1 shim
                     (DCR + auto-approve /authorize). Required for clients
                     like Claude Desktop / Cowork that only support custom
                     MCP connectors via OAuth discovery.
  MUSIC_HOST         (optional) Bind host. Default 127.0.0.1.
  MUSIC_PORT         (optional) Bind port. Default 8766.
  MUSIC_SSL_KEYFILE  (optional) Path to TLS private key (.pem). Both
  MUSIC_SSL_CERTFILE (optional) cert + key must be set together to enable
                     HTTPS. Generate with `mkcert localhost 127.0.0.1 ::1`.
  MUSIC_ALLOWED_HOSTS
                     (optional) Comma-separated extra Host header values
                     to accept (on top of localhost), or "*" to disable
                     host validation entirely. Required when fronting the
                     server with a tunnel / reverse proxy, otherwise
                     FastMCP rejects non-localhost Host headers with
                     HTTP 421.
"""

from __future__ import annotations

import os
import secrets
import time
from typing import Any, Optional
from urllib.parse import urlencode

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import music_library as lib
import music_control as ctl

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route


# --- Configuration -----------------------------------------------------------

API_KEY = (os.environ.get("MUSIC_API_KEY") or "").strip() or None
HOST = os.environ.get("MUSIC_HOST", "127.0.0.1")
PORT = int(os.environ.get("MUSIC_PORT", "8766"))
SSL_KEYFILE = (os.environ.get("MUSIC_SSL_KEYFILE") or "").strip() or None
SSL_CERTFILE = (os.environ.get("MUSIC_SSL_CERTFILE") or "").strip() or None
OAUTH_ENABLED = (os.environ.get("MUSIC_OAUTH") or "").strip().lower() in ("1", "true", "yes")

# Extra Host header values to accept, on top of the localhost defaults FastMCP
# adds automatically. Required when fronting the server with a tunnel /
# reverse proxy (e.g. cloudflared), because MCP's DNS-rebinding-protection
# middleware rejects any Host header not in the allowlist with HTTP 421.
#
# Comma-separated. Bare hostnames (no port) are auto-expanded to "host:*".
# Set to "*" to disable host validation entirely — safe here because the
# /mcp endpoint is still gated by bearer-token / OAuth auth, so a malicious
# webpage can't reach the tools without the token.
ALLOWED_HOSTS_RAW = (os.environ.get("MUSIC_ALLOWED_HOSTS") or "").strip()

_LOCALHOST_BINDS = {"127.0.0.1", "localhost", "::1"}
IS_LOCALHOST = HOST in _LOCALHOST_BINDS

# Safety guardrail: refuse to run unauthenticated on a non-localhost interface.
# Loopback-only is safe-ish without auth because only same-machine processes can
# reach it. Anything else (0.0.0.0, LAN IP, tunnel) needs a token — either a
# static API key or the OAuth shim (which auto-issues short-lived tokens but
# still requires a Bearer header on /mcp).
if not API_KEY and not OAUTH_ENABLED and not IS_LOCALHOST:
    raise SystemExit(
        f"MUSIC_HOST is {HOST!r} (not localhost) but no auth is configured.\n"
        "Refusing to start an unauthenticated server on a non-loopback interface.\n"
        "Either bind to 127.0.0.1, set MUSIC_API_KEY, or set MUSIC_OAUTH=1.\n"
        "Generate a key with:\n"
        "  python3 -c 'import secrets; print(secrets.token_urlsafe(32))'"
    )

# SSL: either both files or neither.
if bool(SSL_KEYFILE) != bool(SSL_CERTFILE):
    raise SystemExit(
        "Set both MUSIC_SSL_KEYFILE and MUSIC_SSL_CERTFILE, or neither."
    )
USE_HTTPS = bool(SSL_KEYFILE and SSL_CERTFILE)


# --- MCP server --------------------------------------------------------------

# Transport security: by default FastMCP's DNS-rebinding-protection middleware
# only accepts Host headers matching localhost variants. Behind a tunnel or
# reverse proxy the upstream Host header is the public hostname, so we need
# to either add it to the allowlist or disable the check.
if ALLOWED_HOSTS_RAW == "*":
    _transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
elif ALLOWED_HOSTS_RAW:
    extra = [h.strip() for h in ALLOWED_HOSTS_RAW.split(",") if h.strip()]
    expanded = []
    for h in extra:
        expanded.append(h)
        if ":" not in h:
            # Bare hostname → also accept with any port (matches FastMCP's
            # "localhost:*" wildcard convention).
            expanded.append(f"{h}:*")
    _transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *expanded],
    )
else:
    _transport_security = None  # FastMCP picks its localhost-only default.

mcp = FastMCP("apple-music", transport_security=_transport_security)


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


# --- HTTP transport + auth ---------------------------------------------------

# --- OAuth 2.1 shim ----------------------------------------------------------
#
# Why this exists: some MCP clients (notably Claude Desktop / Cowork) only
# support "custom" connectors via the OAuth 2.1 + Dynamic Client Registration
# discovery flow described in the MCP authorization spec. They probe
# /.well-known/oauth-protected-resource, register a client, walk through
# /authorize and /token, and only then call /mcp with a Bearer token.
#
# For a single-user local server this is theater — there's no real identity to
# verify. So this shim implements just enough of the dance to satisfy those
# clients: it auto-approves /authorize, hands out random tokens at /token, and
# accepts those tokens on /mcp.
#
# Do NOT enable this on an internet-exposed deployment. It's deliberately
# permissive. Loopback only.

_issued_tokens: set[str] = set()
_pending_codes: dict[str, dict] = {}  # code -> {redirect_uri, expires_at, ...}

_OAUTH_BYPASS_PATHS = ("/register", "/authorize", "/token")


def _base_url_for(request: Request) -> str:
    """Externally-visible base URL, honoring reverse-proxy headers."""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if host:
        return f"{proto}://{host}"
    return f"{request.url.scheme}://{request.url.netloc}"


async def oauth_protected_resource(request: Request):
    """RFC 9728 — Protected Resource Metadata."""
    base = _base_url_for(request)
    return JSONResponse({
        "resource": base,
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [],
    })


async def oauth_authorization_server(request: Request):
    """RFC 8414 — Authorization Server Metadata."""
    base = _base_url_for(request)
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256", "plain"],
        "token_endpoint_auth_methods_supported": ["none"],
    })


async def oauth_register(request: Request):
    """RFC 7591 — Dynamic Client Registration. Issues a static client_id."""
    body: dict = {}
    try:
        if (await request.body()):
            body = await request.json()
    except Exception:
        body = {}
    redirect_uris = body.get("redirect_uris", [])
    return JSONResponse({
        "client_id": "apple-music-mcp-client",
        "client_id_issued_at": int(time.time()),
        "redirect_uris": redirect_uris,
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "application_type": "native",
    })


async def oauth_authorize(request: Request):
    """OAuth 2.1 authorization endpoint — auto-approves, no UI."""
    params = dict(request.query_params)
    redirect_uri = params.get("redirect_uri")
    if not redirect_uri:
        return JSONResponse(
            {"error": "invalid_request", "error_description": "missing redirect_uri"},
            status_code=400,
        )
    code = secrets.token_urlsafe(24)
    _pending_codes[code] = {
        "client_id": params.get("client_id"),
        "redirect_uri": redirect_uri,
        "code_challenge": params.get("code_challenge"),
        "expires_at": time.time() + 300,
    }
    qs = {"code": code}
    if params.get("state"):
        qs["state"] = params["state"]
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(f"{redirect_uri}{sep}{urlencode(qs)}", status_code=302)


async def oauth_token(request: Request):
    """OAuth 2.1 token endpoint — exchanges auth code for access token."""
    form = await request.form()
    grant_type = form.get("grant_type")
    if grant_type != "authorization_code":
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
    code = form.get("code")
    if not code or code not in _pending_codes:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    entry = _pending_codes.pop(code)
    if entry["expires_at"] < time.time():
        return JSONResponse(
            {"error": "invalid_grant", "error_description": "code expired"},
            status_code=400,
        )
    token = secrets.token_urlsafe(32)
    _issued_tokens.add(token)
    return JSONResponse({
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": 86400,
    })


# --- HTTP transport + auth ---------------------------------------------------

class HealthMiddleware(BaseHTTPMiddleware):
    """Short-circuit /health to a 200 OK, no auth required."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/health":
            return PlainTextResponse("ok")
        return await call_next(request)


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Validate Bearer tokens on protected endpoints.

    Accepts:
      - MUSIC_API_KEY (if set) as a long-lived static token
      - Any token previously issued by the OAuth /token endpoint

    Bypasses auth for /.well-known/* discovery and OAuth flow endpoints
    (/register, /authorize, /token) so the discovery dance can complete.

    On 401, includes a WWW-Authenticate header pointing at the resource
    metadata so OAuth-aware clients know how to start the flow.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith("/.well-known/") or path in _OAUTH_BYPASS_PATHS:
            return await call_next(request)

        auth = request.headers.get("authorization", "")
        token = None
        if auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()

        valid = False
        if token:
            if API_KEY and token == API_KEY:
                valid = True
            elif token in _issued_tokens:
                valid = True

        if not valid:
            headers = {}
            if OAUTH_ENABLED:
                base = _base_url_for(request)
                headers["WWW-Authenticate"] = (
                    f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'
                )
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers=headers)

        return await call_next(request)


def build_app():
    app = mcp.streamable_http_app()

    if OAUTH_ENABLED:
        # OAuth metadata + flow endpoints. Inserted at the front of the route
        # list so they take precedence over FastMCP's catch-all.
        oauth_routes = [
            Route("/.well-known/oauth-protected-resource", oauth_protected_resource, methods=["GET"]),
            Route("/.well-known/oauth-protected-resource/mcp", oauth_protected_resource, methods=["GET"]),
            Route("/.well-known/oauth-authorization-server", oauth_authorization_server, methods=["GET"]),
            Route("/.well-known/oauth-authorization-server/mcp", oauth_authorization_server, methods=["GET"]),
            Route("/register", oauth_register, methods=["POST"]),
            Route("/authorize", oauth_authorize, methods=["GET"]),
            Route("/token", oauth_token, methods=["POST"]),
        ]
        for r in reversed(oauth_routes):
            app.router.routes.insert(0, r)

    # Auth is enforced if either API_KEY or OAuth is active.
    if API_KEY or OAUTH_ENABLED:
        app.add_middleware(BearerAuthMiddleware)

    # HealthMiddleware is added last so it runs first (Starlette wraps LIFO).
    app.add_middleware(HealthMiddleware)
    return app


if __name__ == "__main__":
    import uvicorn

    scheme = "https" if USE_HTTPS else "http"
    if OAUTH_ENABLED and API_KEY:
        auth_status = "OAuth shim + static API key (both accepted)"
    elif OAUTH_ENABLED:
        auth_status = "OAuth shim (auto-approve; clients get a token via /authorize)"
    elif API_KEY:
        auth_status = "Bearer token required"
    else:
        auth_status = "DISABLED (no API key, no OAuth)"
    print(f"Apple Music MCP listening on {scheme}://{HOST}:{PORT}")
    print(f"  MCP endpoint: {scheme}://{HOST}:{PORT}/mcp")
    print(f"  Health check: {scheme}://{HOST}:{PORT}/health")
    print(f"  Auth:         {auth_status}")
    if OAUTH_ENABLED:
        print(f"  Discovery:    {scheme}://{HOST}:{PORT}/.well-known/oauth-protected-resource")
    if not API_KEY and not OAUTH_ENABLED and IS_LOCALHOST:
        print("  (Loopback-only bind; only same-machine processes can reach this.)")

    uvicorn_kwargs = dict(host=HOST, port=PORT, log_level="info")
    if USE_HTTPS:
        uvicorn_kwargs["ssl_keyfile"] = SSL_KEYFILE
        uvicorn_kwargs["ssl_certfile"] = SSL_CERTFILE
    uvicorn.run(build_app(), **uvicorn_kwargs)
