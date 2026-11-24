"""API key authentication middleware for the OpenJarvis server."""

from __future__ import annotations

import base64
import logging
import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

_WS_AUTH_PROTOCOL = "openjarvis.auth.v1"
_OAUTH_CALLBACK = re.compile(r"/v1/connectors/[A-Za-z0-9_-]+/oauth/callback")
_WS_KEY_PROTOCOL_PREFIX = "openjarvis.key.b64url."


def _api_keys_match(presented: str, expected: str) -> bool:
    """Compare API keys as bytes so non-ASCII values do not raise ``TypeError``."""
    try:
        presented_bytes = presented.encode("utf-8")
        expected_bytes = expected.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return secrets.compare_digest(presented_bytes, expected_bytes)


# The principal a match on the single shared ``api_key`` authenticates as. It
# is not one of the named callers: it is the key every holder shares.
SHARED_KEY_PRINCIPAL = "api_key"


def read_tokens(token_dir: str | Path | None) -> dict[str, str]:
    """Principal name -> that principal's own secret, read from a directory of
    one file per caller (the file's name is the principal). Empty when the
    directory is unset, absent or holds nothing readable.

    The same store shape the sidecars beside this server already read; they
    integrate over the wire, so the contract is mirrored here rather than
    imported. Values are held in memory only and never logged.
    """
    if not token_dir:
        return {}
    directory = Path(token_dir).expanduser()
    if not directory.is_dir():
        return {}
    tokens: dict[str, str] = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        try:
            secret = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if secret:
            tokens[path.name] = secret
    return tokens


def presented_token(headers) -> str | None:  # noqa: ANN001
    """The bearer credential on the request, or None when there is none."""
    scheme, _, token = headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    token = token.strip()
    return token or None


def principal(headers, tokens: Mapping[str, str]) -> str | None:  # noqa: ANN001
    """The name of the caller whose token was presented, or None for no/unknown
    token. Comparison is constant-time, as the single-key path is."""
    presented = presented_token(headers)
    if presented is None:
        return None
    for name, secret in tokens.items():
        if _api_keys_match(presented, secret):
            return name
    return None


class AuthMiddleware(BaseHTTPMiddleware):
    """Validates ``Authorization: Bearer <key>`` on ``/v1/*`` and ``/api/*`` routes.

    Webhook routes and health checks are exempt — they use
    per-channel signature verification instead.

    With no credential configured the routes are open, which is upstream's
    local default. ``require_auth`` turns that case into a 401 instead: an
    install that wants authentication never serves ``/v1/*`` unauthenticated
    merely because its credential is missing.

    A credential is either the single shared ``api_key`` or one of *tokens*, a
    principal-name -> secret map (see :func:`read_tokens`). Both are accepted
    together, so a deployment can name its callers without every existing
    holder of the shared key losing access; the caller's name is recorded on
    ``request.state.principal``.
    """

    def __init__(
        self,
        app,  # noqa: ANN001
        api_key: str = "",
        *,
        require_auth: bool = False,
        tokens: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(app)
        self._api_key = api_key or os.environ.get("OPENJARVIS_API_KEY", "")
        self._require_auth = require_auth
        # principal -> secret. The shared key, when set, is one more principal
        # in the same table, so authentication has one path and not two.
        self._tokens: dict[str, str] = dict(tokens or {})
        if self._api_key:
            self._tokens.setdefault(SHARED_KEY_PRINCIPAL, self._api_key)

    async def dispatch(self, request: Request, call_next):  # noqa: ANN001
        # Browser CORS preflights never carry Authorization, and rejecting
        # them here means they never reach CORSMiddleware to get
        # Access-Control-Allow-* headers, breaking cross-origin access
        # outright (#758). Do not exempt arbitrary OPTIONS requests: a real
        # preflight is identified by both headers required by the CORS protocol.
        if self._is_cors_preflight(request):
            return await call_next(request)
        if not self._tokens and self._require_auth and self._requires_auth(
            request.url.path
        ):
            # Fail closed rather than open: an install that asked for
            # authentication and configured no credential gets a refusal it can
            # see, not a silently unauthenticated API.
            return JSONResponse(
                {"detail": "Authentication required but no credential is configured"},
                status_code=401,
            )
        if self._tokens and self._requires_auth(request.url.path):
            if not request.headers.get("Authorization", ""):
                return JSONResponse(
                    {"detail": "Missing Authorization header"},
                    status_code=401,
                )
            # Constant-time comparison to avoid leaking a secret via timing.
            caller = principal(request.headers, self._tokens)
            if caller is None:
                return JSONResponse(
                    {"detail": "Invalid API key"},
                    status_code=401,
                )
            # Who called, not merely that someone did: a later change can
            # attribute an approval to the caller that answered it.
            request.state.principal = caller
        return await call_next(request)

    @staticmethod
    def _is_cors_preflight(request: Request) -> bool:
        return (
            request.method == "OPTIONS"
            and bool(request.headers.get("Origin"))
            and bool(request.headers.get("Access-Control-Request-Method"))
        )

    @staticmethod
    def _requires_auth(path: str) -> bool:
        """Protect API routes, metrics and API docs; leave the UI/health open.

        ``/metrics`` exposes request/token counters that should not be readable
        by unauthenticated clients, so it is gated alongside ``/v1`` and
        ``/api``. ``/health`` stays open for liveness probes.

        The OpenAPI schema and its viewers (``/openapi.json``, ``/docs``,
        ``/redoc``) are gated too: on an exposed deployment they hand an
        unauthenticated client a complete map of every route, parameter and
        payload shape — useful reconnaissance for probing the authenticated
        endpoints. This only applies when an API key is configured at all, so
        keyless local use is unchanged.

        The OAuth callback is the one ``/v1`` route left open: the provider's
        redirect cannot carry a bearer token, and the route acts only on a
        single-use ``state`` that an authenticated ``/oauth/start`` minted.
        """
        if _OAUTH_CALLBACK.fullmatch(path):
            return False
        return (
            path.startswith("/v1/")
            or path.startswith("/api/")
            or path == "/metrics"
            or path.startswith("/metrics/")
            or path in ("/openapi.json", "/docs", "/redoc")
            or path.startswith("/docs/")
            or path.startswith("/redoc/")
        )


def generate_api_key() -> str:
    """Generate a new API key with ``oj_sk_`` prefix."""
    return f"oj_sk_{secrets.token_urlsafe(32)}"


def check_bind_safety(
    host: str, *, api_key: str, tokens: Mapping[str, str] | None = None
) -> None:
    """Refuse to bind non-loopback with no credential at all.

    Raises ``SystemExit`` if *host* is not a loopback address and neither
    *api_key* nor a per-principal token store is configured.
    """
    import ipaddress
    import sys

    try:
        is_loop = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loop = host in ("localhost", "")

    if not is_loop and not api_key and not tokens:
        logger.error(
            "Binding to %s requires OPENJARVIS_API_KEY to be set. "
            "Run: jarvis auth generate-key",
            host,
        )
        sys.exit(1)


def _websocket_key_protocol(api_key: str) -> str:
    """Encode an API key as a browser-safe WebSocket protocol token."""
    try:
        encoded = base64.urlsafe_b64encode(api_key.encode("utf-8")).decode("ascii")
    except UnicodeEncodeError:
        return ""
    return f"{_WS_KEY_PROTOCOL_PREFIX}{encoded.rstrip('=')}"


def _offered_websocket_auth(websocket) -> tuple[str, str | None]:  # noqa: ANN001
    """Return the credential protocol and protocol to negotiate, if well formed.

    ASGI exposes the complete, flattened protocol offer in ``scope``. Reading
    it avoids ambiguity from repeated ``Sec-WebSocket-Protocol`` header fields.
    Exactly one stable protocol marker and one encoded credential are required.
    """
    offered = getattr(websocket, "scope", {}).get("subprotocols", [])
    if not isinstance(offered, (list, tuple)) or len(offered) != 2:
        return "", None
    if offered.count(_WS_AUTH_PROTOCOL) != 1:
        return "", None
    credentials = [
        protocol
        for protocol in offered
        if isinstance(protocol, str) and protocol != _WS_AUTH_PROTOCOL
    ]
    if len(credentials) != 1 or not credentials[0].startswith(_WS_KEY_PROTOCOL_PREFIX):
        return "", None
    if credentials[0] == _WS_KEY_PROTOCOL_PREFIX:
        return "", None
    return credentials[0], _WS_AUTH_PROTOCOL


def authenticate_websocket(
    websocket,  # noqa: ANN001
    expected_key: str,
) -> tuple[bool, str | None]:
    """Authenticate a WebSocket and return its negotiated auth subprotocol.

    Programmatic clients can send ``Authorization: Bearer <key>``. Browser
    clients, which cannot set that header, offer ``openjarvis.auth.v1`` plus a
    marked, unpadded base64url encoding of the UTF-8 key. The encoding only
    makes the credential valid subprotocol syntax; it does not make it secret.
    """
    credential_protocol, selected_protocol = _offered_websocket_auth(websocket)

    # Match AuthMiddleware's local, keyless behavior. If a stale client still
    # offers a well-formed auth protocol, negotiate it so the browser does not
    # fail an otherwise allowed handshake.
    if not expected_key:
        return True, selected_protocol

    auth = websocket.headers.get("authorization", "")
    scheme, _, header_token = auth.partition(" ")
    header_valid = scheme.lower() == "bearer" and _api_keys_match(
        header_token, expected_key
    )

    expected_protocol = _websocket_key_protocol(expected_key)
    protocol_valid = bool(credential_protocol and expected_protocol) and (
        _api_keys_match(credential_protocol, expected_protocol)
    )
    return header_valid or protocol_valid, selected_protocol


def websocket_authorized(websocket, expected_key: str) -> bool:  # noqa: ANN001
    """Return ``True`` if a WebSocket connection presents the expected key.

    ``AuthMiddleware`` is a ``BaseHTTPMiddleware`` and never sees WebSocket
    upgrade requests, so streaming endpoints must check the token themselves
    in the handshake before calling ``websocket.accept()``.

    When *expected_key* is empty, authentication is disabled (the loopback /
    local-only default, matching :class:`AuthMiddleware`) and all connections
    are allowed. See :func:`authenticate_websocket` for the supported
    credential transports. URL query parameters are deliberately not accepted
    because request targets commonly appear in access logs and browser history.
    """
    return authenticate_websocket(websocket, expected_key)[0]
