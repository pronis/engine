"""The device token a friend's Pronis website handed this app (the desktop sign-in).

The desktop app puts it in the engine's environment (``OPENJARVIS_DOOR_TOKEN``)
beside the door's address (``OPENJARVIS_DOOR_URL``); it is never written to a
config file. A call to the door that carries no API key of its own (search,
speech, images, the door's MCP) asks here for its header. The token goes only to
that exact origin, so a config that points elsewhere never receives it.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any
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


def door_target() -> tuple[str, dict[str, str], bool] | None:
    """Where this engine reaches its door and who it is there, or None when unset.

    ``[speech] api_base`` set: that guest door (``.../as/<key>/v1``, the key names the
    friend), no credential. Empty: the local proxy at ``[engine.llamacpp] host`` with
    the ``LLAMACPP_API_KEY`` bearer (the owner). The bearer is read now, never kept.
    The third value is True for the proxy.
    """
    from openjarvis.core.config import load_config

    cfg = load_config()
    base = cfg.speech.api_base.rstrip("/")
    headers = door_headers(base)
    if base:
        return base, headers, False
    host = cfg.engine.llamacpp.host.rstrip("/")
    if not host:
        return None
    key = os.environ.get("LLAMACPP_API_KEY", "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return f"{host}/v1", headers, True


# What the door said about its picture and video models, kept briefly so the model
# picker does not cost a door round trip each time it opens.
MEDIA_CACHE_S = 30.0
MEDIA_TIMEOUT_S = 2.0
# How long the fetch itself may run: a door that asks a friend's offline box waits
# out its own listing timeout (3 s) first, so the answer often comes after the
# listing stopped waiting; it then lands in the cache for the next listing.
MEDIA_FETCH_TIMEOUT_S = 15.0
_media_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_media_fetching: dict[str, threading.Thread] = {}
_media_lock = threading.Lock()


def _fetch_media(url: str, headers: dict[str, str]) -> None:
    import httpx

    media: dict[str, Any] | None = None
    try:
        resp = httpx.get(url, headers=headers, timeout=MEDIA_FETCH_TIMEOUT_S)
        if resp.status_code == 200:
            found = resp.json().get("media")
            media = found if isinstance(found, dict) else None
    except (httpx.HTTPError, ValueError, AttributeError):
        media = None
    with _media_lock:
        _media_cache[url] = (time.monotonic(), media)
        _media_fetching.pop(url, None)


def door_media_known() -> dict[str, Any] | None:
    """The ``media`` block the last listing read, with no network call: a tool's
    description is built on every turn. The app's model list is what reads it."""
    with _media_lock:
        hits = [hit for hit in _media_cache.values() if hit[1]]
    return max(hits, key=lambda hit: hit[0])[1] if hits else None


def door_media() -> dict[str, Any] | None:
    """The ``media`` block of the door's model listing, or None for any failure.

    Waits at most ``MEDIA_TIMEOUT_S``; an expired answer is returned at once while
    one background fetch refreshes it.
    """
    try:
        target = door_target()
    except (AttributeError, OSError, ValueError):
        return None
    if target is None:
        return None
    base, headers, proxy = target
    # The proxy's full listing wakes an unloaded model; ``shared=only`` does not.
    url = f"{base}/models" + ("?shared=only" if proxy else "")
    with _media_lock:
        hit = _media_cache.get(url)
        if hit and time.monotonic() - hit[0] < MEDIA_CACHE_S:
            return hit[1]
        worker = _media_fetching.get(url)
        if worker is None:
            worker = threading.Thread(
                target=_fetch_media, args=(url, headers), daemon=True
            )
            _media_fetching[url] = worker
            worker.start()
    if hit:
        return hit[1]
    worker.join(MEDIA_TIMEOUT_S)
    with _media_lock:
        hit = _media_cache.get(url)
    return hit[1] if hit else None
