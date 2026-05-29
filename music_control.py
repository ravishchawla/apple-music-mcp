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
