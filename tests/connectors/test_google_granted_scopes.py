"""A Google connector is connected only when the user granted its own scope.

Google's consent screen lets the user untick each permission, so one shared
token may carry Gmail without Drive, Calendar, Contacts or Tasks.
"""

from __future__ import annotations

import json

import pytest

from openjarvis.connectors import oauth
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
