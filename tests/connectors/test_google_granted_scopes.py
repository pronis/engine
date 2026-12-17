"""A Google connector is connected only when the user granted its own scope.

Google's consent screen lets the user untick each permission, so one shared
token may carry Gmail without Drive, Calendar, Contacts or Tasks.
"""

from __future__ import annotations

import json

import httpx
import pytest

from openjarvis.connectors import google_auth, oauth
from openjarvis.connectors.gcalendar import GCalendarConnector
from openjarvis.connectors.gcontacts import GContactsConnector
from openjarvis.connectors.gdrive import GDriveConnector
from openjarvis.connectors.gmail import GmailConnector
from openjarvis.connectors.google_tasks import GoogleTasksConnector

CONNECTORS = {
    GmailConnector: oauth.GOOGLE_GMAIL_SCOPE,
    GDriveConnector: oauth.GOOGLE_DRIVE_SCOPE,
    GCalendarConnector: oauth.GOOGLE_CALENDAR_SCOPE,
    GContactsConnector: oauth.GOOGLE_CONTACTS_SCOPE,
    GoogleTasksConnector: oauth.GOOGLE_TASKS_SCOPE,
}


def _connector(cls, path):
    if cls is GoogleTasksConnector:
        return cls(credentials_path=str(path))
    return cls(str(path))


def _write(path, scope=None):
    tokens = {"access_token": "a", "refresh_token": "r"}
    if scope is not None:
        tokens["scope"] = scope
    path.write_text(json.dumps(tokens))


def test_every_optional_google_scope_has_a_connector():
    optional = [s for s in oauth.GOOGLE_ALL_SCOPES if s.startswith("https://")]
    assert optional
    assert sorted(optional) == sorted(CONNECTORS.values())


@pytest.mark.parametrize("cls", list(CONNECTORS))
def test_connected_only_with_its_own_scope(tmp_path, cls):
    path = tmp_path / "google.json"
    others = " ".join(s for c, s in CONNECTORS.items() if c is not cls)
    _write(path, f"openid email profile {others}")
    assert _connector(cls, path).is_connected() is False
    _write(path, f"openid {CONNECTORS[cls]}")
    assert _connector(cls, path).is_connected() is True


@pytest.mark.parametrize("cls", list(CONNECTORS))
def test_token_saved_without_scope_field_still_counts(tmp_path, cls):
    path = tmp_path / "google.json"
    _write(path)
    assert _connector(cls, path).is_connected() is True


def test_gmail_readonly_token_still_reads(tmp_path):
    path = tmp_path / "google.json"
    _write(path, "openid https://www.googleapis.com/auth/gmail.readonly")
    assert GmailConnector(str(path)).is_connected() is True


def test_drive_readonly_token_still_reads(tmp_path):
    # Staff connected before the full drive scope existed keep reading.
    path = tmp_path / "google.json"
    _write(path, "openid https://www.googleapis.com/auth/drive.readonly")
    assert GDriveConnector(str(path)).is_connected() is True


def _refuse(monkeypatch, status, body, during=lambda: None):
    def post(url, **_):
        during()
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)


def _refresh(refresh, path):
    try:
        assert refresh(str(path)) is None
    except google_auth.GoogleAuthError:
        pass


REFRESHERS = [google_auth.refresh_access_token, oauth.refresh_google_token]


@pytest.mark.parametrize("refresh", REFRESHERS)
def test_an_expired_sign_in_stops_counting_as_connected(tmp_path, monkeypatch, refresh):
    """Google ends a Testing app's sign-in after 7 days with ``invalid_grant``;
    the app offers the sign-in again only for a service that is not connected."""
    path = tmp_path / "google.json"
    tokens = {"access_token": "a", "token": "a", "refresh_token": "r"}
    path.write_text(json.dumps({**tokens, "client_id": "i", "client_secret": "s"}))
    assert all(_connector(c, path).is_connected() for c in CONNECTORS)
    _refuse(monkeypatch, 400, {"error": "invalid_grant"})
    _refresh(refresh, path)
    assert not any(_connector(c, path).is_connected() for c in CONNECTORS)
    assert json.loads(path.read_text()) == {"client_id": "i", "client_secret": "s"}


@pytest.mark.parametrize("refresh", REFRESHERS)
@pytest.mark.parametrize(
    ("status", "body"),
    [(400, {"error": "invalid_request"}), (503, {}), (400, ["odd"])],
)
def test_any_other_refusal_keeps_the_sign_in(
    tmp_path, monkeypatch, refresh, status, body
):
    path = tmp_path / "google.json"
    tokens = {"access_token": "a", "refresh_token": "r"}
    path.write_text(json.dumps({**tokens, "client_id": "i", "client_secret": "s"}))
    before = path.read_text()
    _refuse(monkeypatch, status, body)
    _refresh(refresh, path)
    assert path.read_text() == before


@pytest.mark.parametrize("refresh", REFRESHERS)
def test_a_new_sign_in_survives_the_old_ones_refusal(tmp_path, monkeypatch, refresh):
    path = tmp_path / "google.json"
    old = {"access_token": "a", "refresh_token": "r", "client_id": "i"}
    old["client_secret"] = "s"
    new = {**old, "access_token": "b", "refresh_token": "r2"}
    path.write_text(json.dumps(old))
    _refuse(
        monkeypatch,
        400,
        {"error": "invalid_grant"},
        during=lambda: path.write_text(json.dumps(new)),
    )
    _refresh(refresh, path)
    assert json.loads(path.read_text()) == new
