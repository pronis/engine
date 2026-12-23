"""The device token a friend's Pronis website handed this app (the desktop sign-in).

The desktop app puts it in the engine's environment (``OPENJARVIS_DOOR_TOKEN``)
beside the door's address (``OPENJARVIS_DOOR_URL``); it is never written to a
config file. A call to the door that carries no API key of its own (search,
speech, images, the door's MCP) asks here for its header. The token goes only to
that exact origin, so a config that points elsewhere never receives it.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit


def _origin_and_path(url: str) -> tuple[str, str, str]:
    parts = urlsplit(url.strip())
    return parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/")


def door_token(url: str) -> str:
    """The token for ``url`` if it is under the door's address, else an empty string."""
    token = os.environ.get("OPENJARVIS_DOOR_TOKEN", "").strip()
    door = os.environ.get("OPENJARVIS_DOOR_URL", "").strip()
    if not token or not door or not url:
        return ""
    d_scheme, d_host, d_path = _origin_and_path(door)
    scheme, host, path = _origin_and_path(url)
    if not d_scheme or not d_host or (scheme, host) != (d_scheme, d_host):
        return ""
    if d_path and path != d_path and not path.startswith(d_path + "/"):
        return ""
    return token


def door_headers(url: str) -> dict[str, str]:
    """``{"Authorization": "Bearer <token>"}`` for a call to the door, else ``{}``."""
    token = door_token(url)
    return {"Authorization": f"Bearer {token}"} if token else {}
