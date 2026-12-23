"""Regression tests for the connectors-router OAuth flow (issue #512).

These tests reproduce the three coupled defects that prevented Google Drive
(and its Google siblings) from ever completing OAuth and appearing in Data
Sources, and assert the fixed behaviour:

(A/B) ``POST /connect`` with a pasted ``client_id:client_secret`` pair must
      persist the client credentials and return an ``oauth_required`` directive
      pointing at ``/oauth/start`` — NOT silently spawn a background browser
      thread and report a perpetual ``pending`` state.
(C-1) ``GET /oauth/start`` must return a redirect to the provider's consent
      page (regression: HTTP 422 because ``request: Request`` was mis-bound as
      a query param under ``from __future__ import annotations`` + a local
      ``Request`` import).
(C-2) ``GET /oauth/callback`` must read ``request.base_url`` and exchange the
      code for tokens without crashing (regression: ``request`` defaulted to
      ``None`` → ``AttributeError``), persisting the access token to every
      Google credential file and flipping ``is_connected()`` to True.

All tests are hermetic: the connectors directory, the shared Google
credentials path, and every Google connector's default credentials path are
redirected to ``tmp_path`` so the suite neither depends on nor pollutes
``~/.openjarvis/connectors`` (a real source of spurious failures — see the
verifier note on ``resolve_google_credentials`` silently substituting the
shared file when the caller-supplied path does not yet exist on disk).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import patch

import pytest

fastapi = pytest.importorskip("fastapi", reason="requires the 'server' extra")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

_CLIENT_PAIR = "myid-123.apps.googleusercontent.com:GOCSPX-secret"
_CLIENT_ID = "myid-123.apps.googleusercontent.com"

_ALL_GOOGLE_FILES = (
    "google.json",
    "gdrive.json",
    "gcalendar.json",
    "gcontacts.json",
    "gmail.json",
    "google_tasks.json",
)


@pytest.fixture()
def hermetic_connectors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect all Google credential paths into *tmp_path*.

    Ensures connector instances created by the router's ``_get_or_create``
    resolve to the same directory the OAuth callback writes to, and that the
    test leaves ``~/.openjarvis`` untouched.

    Why this is more than a one-line monkeypatch: the autouse registry-clear
    fixture causes ``_ensure_connectors_registered()`` to ``importlib.reload``
    each connector module on the first router call, which re-executes the
    module body. To survive that reload we patch ``DEFAULT_CONFIG_DIR`` at its
    *source* (``openjarvis.core.config``) — every connector re-derives
    ``_DEFAULT_CREDENTIALS_PATH`` from it on reload, so the tmp dir sticks.
    We also pre-register + pre-reload the connectors inside the fixture so the
    reload happens while the patch is live, then reset module state on
    teardown so a later test that imports these modules fresh is unaffected.
    """
    import importlib
    import sys

    import openjarvis.connectors.oauth as oauth_mod
    import openjarvis.core.config as config_mod
    import openjarvis.server.connectors_router as router_mod
    from openjarvis.core.registry import ConnectorRegistry

    conn_dir = tmp_path / "connectors"
    conn_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(config_mod, "DEFAULT_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(oauth_mod, "_CONNECTORS_DIR", conn_dir)
    monkeypatch.setattr(
        oauth_mod, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(conn_dir / "google.json")
    )

    # Force the connector modules to re-derive their default paths from the
    # patched DEFAULT_CONFIG_DIR now, before any request, and register them so
    # the router's lazy reload-on-empty-registry path is a no-op.
    google_mods = [
        "openjarvis.connectors.gdrive",
        "openjarvis.connectors.gcalendar",
        "openjarvis.connectors.gcontacts",
        "openjarvis.connectors.gmail",
        "openjarvis.connectors.google_tasks",
        # Non-Google OAuth providers (Spotify, Strava) derive their default
        # credentials path from DEFAULT_CONFIG_DIR the same way -- reload
        # them too so the client-pair-detection tests below are hermetic.
        "openjarvis.connectors.spotify",
        "openjarvis.connectors.strava",
    ]
    # A module imported earlier in the run already registered its connector;
    # reloading it into a populated registry raises "already has an entry".
    ConnectorRegistry.clear()
    for name in google_mods:
        module = importlib.import_module(name)
        # Always execute each decorator under the patched config root. Merely
        # reloading modules that happen to be cached made this fixture depend
        # on collection order and could leave the registry empty.
        importlib.reload(module)

    router_mod._instances.clear()
    yield conn_dir
    router_mod._instances.clear()
    ConnectorRegistry.clear()
    # Restore the config root before reloading. Fixture finalizers otherwise
    # run in dependency order (this teardown before monkeypatch's), which used
    # to bake the temporary directory back into module-level defaults.
    monkeypatch.undo()
    for name in google_mods:
        module = sys.modules.get(name)
        if module is not None:
            importlib.reload(module)


@pytest.fixture(autouse=True)
def _no_real_sync() -> Iterator[None]:
    """A callback starts a sync thread per granted service; a real one would call
    Google's token endpoint and outlive the test, landing in a later test's patch
    of httpx (seen in test_gmail's refresh test under -n auto)."""
    from openjarvis.connectors.sync_engine import SyncEngine

    with patch.object(SyncEngine, "sync", lambda self, connector, **_: 0):
        yield
        # Still patched while they finish: a thread reaching sync() after the test would
        # run the real one.
        for t in threading.enumerate():
            if t.name.endswith("(_run_sync)"):
                t.join(10)


@pytest.fixture()
def client(hermetic_connectors: Path) -> Iterator[TestClient]:
    from openjarvis.server.connectors_router import create_connectors_router

    app = FastAPI()
    app.include_router(create_connectors_router())
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# Defect A/B — POST /connect must not silently spawn a background OAuth thread
# ---------------------------------------------------------------------------


def _state(client: TestClient, connector_id: str = "gdrive") -> str:
    """The single-use state an authenticated /oauth/start mints for a consent page."""
    from urllib.parse import parse_qs, urlparse

    resp = client.get(
        f"/v1/connectors/{connector_id}/oauth/start",
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    return parse_qs(urlparse(resp.json()["auth_url"]).query)["state"][0]


@pytest.mark.parametrize(
    "connector_id", ["gdrive", "gcalendar", "gcontacts", "gmail", "google_tasks"]
)
def test_connect_client_pair_returns_oauth_required_no_browser(
    client: TestClient, hermetic_connectors: Path, connector_id: str
) -> None:
    """Pasting client_id:secret persists creds + asks the UI to run the flow.

    Covers every Google connector that shares the OAuth provider, proving the
    sibling connectors are fixed too (not just gdrive).
    """
    with patch("openjarvis.core.open_browser") as mock_browser:
        resp = client.post(
            f"/v1/connectors/{connector_id}/connect", json={"code": _CLIENT_PAIR}
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "oauth_required"
    assert body["oauth_start"] == f"/v1/connectors/{connector_id}/oauth/start"
    assert body["connected"] is False
    # No fire-and-forget browser thread (the root cause of "nothing happens").
    mock_browser.assert_not_called()

    # Client credentials persisted to EVERY Google credential file so a single
    # consent covers all Google connectors.
    for filename in _ALL_GOOGLE_FILES:
        path = hermetic_connectors / filename
        assert path.exists(), f"{filename} not written"
        assert json.loads(path.read_text())["client_id"] == _CLIENT_ID


def test_connect_malformed_client_pair_raises_400(
    client: TestClient,
) -> None:
    """A blank secret surfaces an actionable 400 — not a silent pending state."""
    resp = client.post(
        "/v1/connectors/gdrive/connect",
        json={"code": "myid-123.apps.googleusercontent.com:"},
    )
    assert resp.status_code == 400
    assert "CLIENT_ID:CLIENT_SECRET" in resp.json()["detail"]


def test_connect_raw_token_still_handled(
    client: TestClient, hermetic_connectors: Path
) -> None:
    """A raw token (not a client pair) still flows through handle_callback."""
    resp = client.post(
        "/v1/connectors/gdrive/connect", json={"token": "ya29.raw-access-token"}
    )
    assert resp.status_code == 200, resp.text
    saved = json.loads((hermetic_connectors / "gdrive.json").read_text())
    assert saved.get("token") == "ya29.raw-access-token"


# ---------------------------------------------------------------------------
# Non-Google OAuth providers (Spotify, Strava) — the client-pair detection
# only recognized Google's client ID format (`.apps.googleusercontent.com`),
# so pasting a Spotify or Strava client_id:client_secret pair silently fell
# through to the raw-token path instead of registering credentials and
# returning oauth_required. The UI's "connect this account" flow for any
# non-Google OAuth connector was unreachable as a result.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "connector_id,credentials_file",
    [("spotify", "spotify.json"), ("strava", "strava.json")],
)
def test_connect_client_pair_returns_oauth_required_for_non_google_providers(
    client: TestClient,
    hermetic_connectors: Path,
    connector_id: str,
    credentials_file: str,
) -> None:
    pair = f"{connector_id}-client-id:{connector_id}-client-secret"

    with patch("openjarvis.core.open_browser") as mock_browser:
        resp = client.post(
            f"/v1/connectors/{connector_id}/connect", json={"code": pair}
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "oauth_required"
    assert body["oauth_start"] == f"/v1/connectors/{connector_id}/oauth/start"
    assert body["connected"] is False
    mock_browser.assert_not_called()

    saved = json.loads((hermetic_connectors / credentials_file).read_text())
    assert saved["client_id"] == f"{connector_id}-client-id"
    assert saved["client_secret"] == f"{connector_id}-client-secret"


def test_connect_malformed_client_pair_raises_400_for_spotify(
    client: TestClient,
) -> None:
    """A blank secret surfaces an actionable 400 for non-Google providers too."""
    resp = client.post(
        "/v1/connectors/spotify/connect", json={"code": "some-client-id:"}
    )
    assert resp.status_code == 400
    assert "CLIENT_ID:CLIENT_SECRET" in resp.json()["detail"]


def test_google_client_pair_detection_unaffected_by_generalization(
    client: TestClient, hermetic_connectors: Path
) -> None:
    """Guard against regressing defect A/B: Google's pair must still only be
    recognized via its distinctive client ID suffix, not just any colon."""
    resp = client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "oauth_required"
    saved = json.loads((hermetic_connectors / "gdrive.json").read_text())
    assert saved["client_id"] == _CLIENT_ID


# ---------------------------------------------------------------------------
# Defect C-1 — GET /oauth/start must redirect (was HTTP 422)
# ---------------------------------------------------------------------------


def test_oauth_start_redirects_to_consent(
    client: TestClient,
) -> None:
    # First save client creds via the connect call.
    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})

    resp = client.get("/v1/connectors/gdrive/oauth/start", follow_redirects=False)
    # FastAPI's RedirectResponse defaults to 307; any 3xx is a pass (was 422).
    assert resp.status_code in (302, 307), resp.text
    location = resp.headers["location"]
    assert location.startswith("https://accounts.google.com/o/oauth2/v2/auth")
    assert _CLIENT_ID in location
    # redirect_uri must point back at OUR in-process callback.
    assert "oauth%2Fcallback" in location or "oauth/callback" in location


def test_oauth_start_without_creds_returns_400(client: TestClient) -> None:
    resp = client.get("/v1/connectors/gdrive/oauth/start", follow_redirects=False)
    assert resp.status_code == 400
    assert "client credentials" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# Defect C-2 — GET /oauth/callback must exchange + persist (was 500 on None)
# ---------------------------------------------------------------------------


def test_oauth_callback_exchanges_and_connects(
    client: TestClient, hermetic_connectors: Path
) -> None:
    import openjarvis.connectors.oauth as oauth_mod

    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})

    fake_tokens = {
        "access_token": "ya29.REAL",
        "refresh_token": "1//REAL",
        "token_type": "Bearer",
        "expires_in": 3600,
        "scope": "https://www.googleapis.com/auth/drive openid",
    }
    with patch.object(oauth_mod, "_exchange_token", return_value=fake_tokens) as ex:
        resp = client.get(
            "/v1/connectors/gdrive/oauth/callback",
            params={"code": "authcode123", "state": _state(client)},
        )

    assert resp.status_code == 200, resp.text
    assert "Connected!" in resp.text
    ex.assert_called_once()

    # Access token written to ALL Google credential files.
    for filename in _ALL_GOOGLE_FILES:
        saved = json.loads((hermetic_connectors / filename).read_text())
        assert saved["access_token"] == "ya29.REAL"
        assert saved["refresh_token"] == "1//REAL"
        assert saved["scope"] == "https://www.googleapis.com/auth/drive openid"

    # The connector now reports connected, and GET /connectors agrees.
    from openjarvis.connectors.gdrive import GDriveConnector

    assert GDriveConnector().is_connected() is True

    listing = client.get("/v1/connectors").json()["connectors"]
    gdrive = next(c for c in listing if c["connector_id"] == "gdrive")
    assert gdrive["connected"] is True


def test_oauth_callback_error_param_renders_failure(client: TestClient) -> None:
    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    resp = client.get(
        "/v1/connectors/gdrive/oauth/callback",
        params={"error": "access_denied", "state": _state(client)},
    )
    assert resp.status_code == 400
    assert "access_denied" in resp.text


def test_oauth_callback_error_is_shown_as_text_not_markup(client: TestClient) -> None:
    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    resp = client.get(
        "/v1/connectors/gdrive/oauth/callback",
        params={"error": "<script>x()</script>", "state": _state(client)},
    )
    assert "<script>x()" not in resp.text
    assert "&lt;script&gt;x()" in resp.text


def test_oauth_callback_exchange_failure_renders_error(
    client: TestClient,
) -> None:
    import openjarvis.connectors.oauth as oauth_mod

    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})

    def _boom(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError("token endpoint 400")

    with patch.object(oauth_mod, "_exchange_token", side_effect=_boom):
        resp = client.get(
            "/v1/connectors/gdrive/oauth/callback",
            params={"code": "bad", "state": _state(client)},
        )

    assert resp.status_code == 500
    assert "Token Exchange Failed" in resp.text


def test_oauth_callback_rejects_missing_access_token_without_false_success(
    client: TestClient,
    hermetic_connectors: Path,
) -> None:
    """Client credentials alone must not complete the consent flow."""
    import openjarvis.connectors.oauth as oauth_mod

    client.post("/v1/connectors/spotify/connect", json={"code": "id:secret"})
    with patch.object(
        oauth_mod,
        "_exchange_token",
        return_value={"refresh_token": "refresh-only"},
    ):
        resp = client.get(
            "/v1/connectors/spotify/oauth/callback",
            params={"code": "bad-payload", "state": _state(client, "spotify")},
        )

    assert resp.status_code == 500
    assert "Token Exchange Failed" in resp.text
    assert "Connected!" not in resp.text
    saved = json.loads((hermetic_connectors / "spotify.json").read_text())
    assert "access_token" not in saved

    from openjarvis.connectors.spotify import SpotifyConnector

    assert SpotifyConnector().is_connected() is False


def test_connector_list_says_whether_a_google_app_is_on_the_box(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The new-chat Sign in with Google reads has_credentials from the list alone.
    monkeypatch.delenv("OPENJARVIS_GOOGLE_CLIENT_FILE", raising=False)
    monkeypatch.delenv("OPENJARVIS_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENJARVIS_GOOGLE_CLIENT_SECRET", raising=False)

    def has_google_app() -> bool:
        listing = client.get("/v1/connectors").json()["connectors"]
        rows = {c["connector_id"]: c for c in listing}
        assert rows, "the list must not be empty"
        return rows["gdrive"]["oauth_setup"]["has_credentials"]

    assert has_google_app() is False

    client_file = tmp_path / "google-client.json"
    installed = {"client_id": _CLIENT_ID, "client_secret": "s"}
    client_file.write_text(json.dumps({"installed": installed}))
    monkeypatch.setenv("OPENJARVIS_GOOGLE_CLIENT_FILE", str(client_file))
    assert has_google_app() is True


def test_oauth_callback_acts_only_on_a_state_its_start_minted(
    client: TestClient, hermetic_connectors: Path
) -> None:
    # The callback is open to a request with no bearer token, so the state is its guard.
    import openjarvis.connectors.oauth as oauth_mod

    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    good = _state(client)
    tokens = {"access_token": "ya29.X", "token_type": "Bearer", "expires_in": 3600}

    def back(state: str | None, connector_id: str = "gdrive") -> int:
        params = {"code": "c"} if state is None else {"code": "c", "state": state}
        url = f"/v1/connectors/{connector_id}/oauth/callback"
        return client.get(url, params=params).status_code

    with patch.object(oauth_mod, "_exchange_token", return_value=tokens) as ex:
        assert back(None) == 400
        assert back("forged") == 400
        assert back(good + "x") == 400
        # minted for gdrive: another connector's callback refuses it and uses it up
        other = _state(client)
        assert back(other, "gcalendar") == 400
        assert back(other) == 400
        ex.assert_not_called()

        assert back(good) == 200
        assert back(good) == 400  # single use
        assert ex.call_count == 1


def test_oauth_start_names_the_consent_page_as_json_with_a_state(
    client: TestClient,
) -> None:
    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    first, second = _state(client), _state(client)
    assert len(first) >= 32 and first != second


def test_oauth_callback_starts_a_sync_for_every_service_the_sign_in_granted(
    client: TestClient,
) -> None:
    """One Google sign-in (the new chat's button) fills Drive and Calendar at once.

    Before the fix the callback only wrote the tokens: a sign-in from a new
    chat left ``sync_state`` empty until someone pressed Sync on each card.
    """
    import threading
    import time

    import openjarvis.connectors.oauth as oauth_mod
    from openjarvis.connectors.sync_engine import SyncEngine

    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    synced: list[str] = []
    done = threading.Event()

    def _fake_sync(self: Any, connector: Any, **_: Any) -> int:
        synced.append(connector.connector_id)
        if len(synced) >= 2:
            done.set()
        return 0

    tokens = {
        "access_token": "ya29.REAL",
        "refresh_token": "1//REAL",
        "scope": f"{oauth_mod.GOOGLE_DRIVE_SCOPE} {oauth_mod.GOOGLE_CALENDAR_SCOPE}",
    }
    with (
        patch.object(oauth_mod, "_exchange_token", return_value=tokens),
        patch.object(SyncEngine, "sync", _fake_sync),
    ):
        resp = client.get(
            "/v1/connectors/gcalendar/oauth/callback",
            params={"code": "authcode123", "state": _state(client, "gcalendar")},
        )
        assert resp.status_code == 200, resp.text
        assert done.wait(10), synced
        time.sleep(0.2)  # a third, ungranted service would have started by now

    assert sorted(synced) == ["gcalendar", "gdrive"]


# ---------------------------------------------------------------------------
# An engine behind a door (a friend's engine on a shared box, reached from a
# web site): Google sends the person back to the site's one address, the door
# routes it here by its state, and the door adds the app's secret to the token
# calls, so the engine never holds it.
# ---------------------------------------------------------------------------

_SITE_CALLBACK = "https://site.example/agent/oauth/google/callback"


def test_a_fixed_callback_address_is_the_redirect_both_ways(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.parse import parse_qs, urlparse

    import openjarvis.connectors.oauth as oauth_mod

    monkeypatch.setenv("OPENJARVIS_OAUTH_REDIRECT_URI", _SITE_CALLBACK)
    client.post("/v1/connectors/gcalendar/connect", json={"code": _CLIENT_PAIR})
    resp = client.get(
        "/v1/connectors/gcalendar/oauth/start",
        headers={"Accept": "application/json"},
    )
    query = parse_qs(urlparse(resp.json()["auth_url"]).query)
    assert query["redirect_uri"] == [_SITE_CALLBACK]

    tokens = {"access_token": "ya29.X", "token_type": "Bearer", "expires_in": 3600}
    with patch.object(oauth_mod, "_exchange_token", return_value=tokens) as ex:
        back = client.get(
            "/v1/connectors/gcalendar/oauth/callback",
            params={"code": "c", "state": query["state"][0]},
        )
    assert back.status_code == 200, back.text
    # Google refuses an exchange whose redirect_uri differs from the consent's.
    assert ex.call_args.args[4] == _SITE_CALLBACK


def test_oauth_start_passes_the_signed_in_address_on_as_a_hint(
    client: TestClient,
) -> None:
    from urllib.parse import parse_qs, urlparse

    client.post("/v1/connectors/gmail/connect", json={"code": _CLIENT_PAIR})

    def query(params: dict) -> dict:
        resp = client.get(
            "/v1/connectors/gmail/oauth/start",
            params=params,
            headers={"Accept": "application/json"},
        )
        return parse_qs(urlparse(resp.json()["auth_url"]).query)

    assert query({"login_hint": "friend@example.org"})["login_hint"] == [
        "friend@example.org"
    ]
    assert "login_hint" not in query({})
    assert "login_hint" not in query({"login_hint": ""})


def test_a_door_token_address_takes_every_google_token_call(
    hermetic_connectors: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    import openjarvis.connectors.google_auth as google_auth
    import openjarvis.connectors.oauth as oauth_mod

    door = "http://127.0.0.1:18719/as/key/google/token"
    monkeypatch.setenv("OPENJARVIS_GOOGLE_TOKEN_URL", door)
    # The door adds the real secret; the engine's copy is a stand-in.
    creds = hermetic_connectors / "gmail.json"
    creds.write_text(
        json.dumps(
            {
                "access_token": "old",
                "refresh_token": "1//r",
                "client_id": _CLIENT_ID,
                "client_secret": "added-by-the-door",
            }
        )
    )
    seen: list[str] = []

    def post(url: str, **_: Any) -> httpx.Response:
        seen.append(url)
        return httpx.Response(
            200,
            json={"access_token": "new", "expires_in": 3600},
            request=httpx.Request("POST", url),
        )

    google = oauth_mod.get_provider_for_connector("gmail")
    strava = oauth_mod.get_provider_for_connector("strava")
    with patch.object(httpx, "post", side_effect=post):
        oauth_mod._exchange_token(google, "c", _CLIENT_ID, "x", _SITE_CALLBACK)
        oauth_mod.exchange_google_token("c", _CLIENT_ID, "x", _SITE_CALLBACK)
        assert oauth_mod.refresh_google_token(str(creds)) == "new"
        assert google_auth.refresh_access_token(str(creds)) == "new"
        oauth_mod._exchange_token(strava, "c", "id", "secret", "http://x/cb")
    assert seen == [door] * 4 + [strava.token_endpoint]

    monkeypatch.delenv("OPENJARVIS_GOOGLE_TOKEN_URL")
    seen.clear()
    with patch.object(httpx, "post", side_effect=post):
        oauth_mod.refresh_google_token(str(creds))
    assert seen == ["https://oauth2.googleapis.com/token"]


def test_both_close_pages_run_only_the_one_script_a_site_policy_allows_by_hash(
    client: TestClient, hermetic_connectors: Path
) -> None:
    # A site in front (pronis's Caddyfile) allows exactly this script by its sha256 in
    # a strict Content-Security-Policy; any other inline script would be blocked there.
    import base64
    import hashlib
    import re

    import openjarvis.connectors.oauth as oauth_mod
    from openjarvis.server.connectors_router import CLOSE_TAB_SCRIPT

    digest = hashlib.sha256(CLOSE_TAB_SCRIPT.encode()).digest()
    pinned = "F4BURz9d0f7iayIPFF2DsUdQpGkWbgkeM3uAINzjw18="
    assert base64.b64encode(digest).decode() == pinned
    client.post("/v1/connectors/gdrive/connect", json={"code": _CLIENT_PAIR})
    tokens = {"access_token": "ya29.T", "refresh_token": "1//T", "expires_in": 3600}
    with patch.object(oauth_mod, "_exchange_token", return_value=tokens):
        ok = client.get(
            "/v1/connectors/gdrive/oauth/callback",
            params={"code": "c", "state": _state(client)},
        )
    failed = client.get(
        "/v1/connectors/gdrive/oauth/callback",
        params={"error": "access_denied", "state": _state(client)},
    )

    for page in (ok, failed):
        assert re.findall(r"<script>(.*?)</script>", page.text) == [CLOSE_TAB_SCRIPT]
