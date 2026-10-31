"""gdrive_save, gdrive_bin, calendar_add_event: bounded writes. Fake Google."""

from __future__ import annotations

import importlib
import json
from datetime import datetime, timedelta

import pytest

from openjarvis.tools import gcalendar_tools, gdrive_tools
from tests.connectors import google_fake_api
from tests.connectors.google_fake_api import DOC, FOLDER, set_scope

google = google_fake_api.google  # fixture re-exported by name

WRITE_TOOLS = {
    "gdrive_save": gdrive_tools.GDriveSaveTool,
    "gdrive_bin": gdrive_tools.GDriveBinTool,
    "calendar_add_event": gcalendar_tools.CalendarAddEventTool,
}
DRIVE_READONLY = "openid https://www.googleapis.com/auth/drive.readonly"


def _run(tool: str, /, **params):
    return WRITE_TOOLS[tool]().execute(**params)


def _writes(fake):
    return [c for c in fake.calls if c[0] != "GET"]


@pytest.fixture()
def bin_name(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    monkeypatch.setenv("OPENJARVIS_CONFIG", str(cfg))

    def use(name: str) -> None:
        cfg.write_text(f'[tools.gdrive]\nbin_folder = "{name}"\n')

    return use


# -- registration ----------------------------------------------------------


def test_registered_with_the_connectors_spec() -> None:
    from openjarvis.connectors.gcalendar import GCalendarConnector
    from openjarvis.connectors.gdrive import GDriveConnector
    from openjarvis.core.registry import ToolRegistry
    from openjarvis.security.capabilities import DEFAULT_TOOL_CAPABILITIES

    for mod in (gdrive_tools, gcalendar_tools):
        importlib.reload(mod)
    specs = {
        t.name: t
        for c in (GDriveConnector(), GCalendarConnector())
        for t in c.mcp_tools()
    }
    for name in WRITE_TOOLS:
        assert ToolRegistry.get(name)().spec == specs[name]
        assert DEFAULT_TOOL_CAPABILITIES[name] == ["network:fetch"]


def test_no_tool_can_name_guests_or_an_existing_target_to_overwrite() -> None:
    props = {n: set(t().spec.parameters["properties"]) for n, t in WRITE_TOOLS.items()}
    assert props["calendar_add_event"] == {
        "title",
        "start",
        "end",
        "description",
        "location",
    }
    assert props["gdrive_save"] == {"name", "text", "folder"}
    assert props["gdrive_bin"] == {"file_id"}


# -- the property: no write tool can delete or trash ----------------------


def _happy(google, bin_name) -> dict:
    """Every write tool's happy path, so the property sees all of them."""
    fid = google.add_file("Old notes")
    return {
        "gdrive_save": {"name": "Notes", "text": "hello"},
        "gdrive_bin": {"file_id": fid},
        "calendar_add_event": {
            "title": "Lunch",
            "start": "2026-11-03T12:00:00+01:00",
            "end": "2026-11-03T13:00:00+01:00",
        },
    }


def test_no_write_tool_deletes_trashes_or_edits(google, bin_name) -> None:
    happy = _happy(google, bin_name)
    assert set(happy) == set(WRITE_TOOLS)  # the population is every write tool
    for name, params in happy.items():
        before = len(_writes(google))
        res = _run(name, **params)
        assert res.success, (name, res.content)
        assert len(_writes(google)) > before, name  # it really wrote
    assert _writes(google)
    for method, url, query, payload in google.calls:
        blob = json.dumps([query, payload if not isinstance(payload, bytes) else ""])
        assert method in {"GET", "POST", "PATCH"}, (method, url)
        assert "/trash" not in url, url
        # Reads filter on "trashed = false"; only a write could set it.
        if method != "GET":
            assert "trashed" not in blob and "trashed" not in str(payload), url
        if method == "PATCH":
            assert set(query) <= {"addParents", "removeParents", "fields"}
            assert payload == {}


# -- gdrive_save ------------------------------------------------------------


def test_save_creates_a_new_google_doc_from_text(google) -> None:
    res = _run("gdrive_save", name="Minutes\n  2026", text="Line one\nÉtape deux")
    assert res.success and "Saved a new Google Doc 'Minutes 2026'" in res.content
    (call,) = _writes(google)
    method, url, query, body = call
    assert (method, query["uploadType"]) == ("POST", "multipart")
    assert url == "https://www.googleapis.com/upload/drive/v3/files"
    (fid,) = google.files
    f = google.files[fid]
    assert (f["name"], f["mimeType"], f["parents"]) == ("Minutes 2026", DOC, ["root"])
    assert google.texts[fid] == "Line one\nÉtape deux"
    assert f"id: {fid}" in res.content and "Link: https://docs.example/" in res.content


def test_save_into_a_named_existing_folder(google) -> None:
    folder = google.add_file("Reports", FOLDER)
    other = google.add_file("Other", FOLDER)
    res = _run("gdrive_save", name="Q3", text="x", folder="Reports")
    assert res.success and "in Reports" in res.content
    saved = [f for f in google.files.values() if f["name"] == "Q3"][0]
    assert saved["parents"] == [folder] and other not in saved["parents"]


def test_save_escapes_the_folder_name_in_the_query(google) -> None:
    google.add_file("a family member's \\ stuff", FOLDER)
    assert _run("gdrive_save", name="n", text="t", folder="a family member's \\ stuff").success
    q = google.calls[0][2]["q"]
    assert "name = 'a family member\\'s \\\\ stuff'" in q


def test_save_refuses_a_missing_or_ambiguous_folder_and_never_creates_one(
    google,
) -> None:
    res = _run("gdrive_save", name="n", text="t", folder="Nope")
    assert res.success is False and "No folder named 'Nope'" in res.content
    google.add_file("Twin", FOLDER)
    google.add_file("Twin", FOLDER)
    res = _run("gdrive_save", name="n", text="t", folder="Twin")
    assert res.success is False and "2 folders are named 'Twin'" in res.content
    assert _writes(google) == []
    assert all(f["mimeType"] == FOLDER for f in google.files.values())


def test_save_a_trashed_or_file_named_folder_is_not_a_folder(google) -> None:
    google.add_file("Reports", DOC)  # a Doc with the folder's name
    res = _run("gdrive_save", name="n", text="t", folder="Reports")
    assert res.success is False and "No folder" in res.content


def test_save_refuses_bad_input_without_any_call(google) -> None:
    for params in (
        {"name": "", "text": "t"},
        {"name": "n", "text": "  "},
        {"name": "n", "text": None},
        {"name": 5, "text": "t"},
        {"name": "x" * 301, "text": "t"},
        {"name": "n", "text": "x" * 200_001},
        {"name": "n", "text": "t", "folder": "f" * 301},
    ):
        assert _run("gdrive_save", **params).success is False, params
    assert google.calls == []


def test_save_cannot_overwrite_whatever_the_name(google) -> None:
    google.add_file("Notes", DOC, text="original")
    assert _run("gdrive_save", name="Notes", text="new").success
    assert sorted(google.texts.values()) == ["new", "original"]  # two files
    assert [c[0] for c in _writes(google)] == ["POST"]


def test_save_on_a_readonly_token_says_reconnect_and_calls_nothing(google) -> None:
    set_scope(google, DRIVE_READONLY)
    res = _run("gdrive_save", name="n", text="t")
    assert res.success is False and "Reconnect Google" in res.content
    assert google.calls == []


def test_save_403_is_the_reconnect_message(google) -> None:
    google.fail_status = 403
    res = _run("gdrive_save", name="n", text="t")
    assert res.success is False and "Reconnect Google" in res.content


# -- gdrive_bin -------------------------------------------------------------


def test_bin_creates_the_folder_once_and_moves_the_file(google, bin_name) -> None:
    fid = google.add_file("Old", parents=("root",))
    res = _run("gdrive_bin", file_id=fid)
    assert res.success and "Moved 'Old' to Assistant bin" in res.content
    assert "Nothing was deleted" in res.content
    (bin_,) = [f for f in google.files.values() if f["mimeType"] == FOLDER]
    assert bin_["name"] == "Assistant bin" and bin_["parents"] == ["root"]
    assert google.files[fid]["parents"] == [bin_["id"]]
    assert [c[0] for c in _writes(google)] == ["POST", "PATCH"]
    # a second file reuses the folder
    other = google.add_file("Older")
    assert _run("gdrive_bin", file_id=other).success
    assert len([f for f in google.files.values() if f["mimeType"] == FOLDER]) == 1


def test_bin_uses_the_configured_name(google, bin_name) -> None:
    bin_name("Corbeille IA")
    existing = google.add_file("Corbeille IA", FOLDER)
    fid = google.add_file("Old")
    assert _run("gdrive_bin", file_id=fid).success
    assert google.files[fid]["parents"] == [existing]
    assert _writes(google)[0][0] == "PATCH"  # found, so not created


def test_bin_removes_every_old_parent(google, bin_name) -> None:
    a = google.add_file("A", FOLDER)
    b = google.add_file("B", FOLDER)
    fid = google.add_file("Doc", parents=(a, b))
    assert _run("gdrive_bin", file_id=fid).success
    (bin_,) = [f for f in google.files.values() if f["name"] == "Assistant bin"]
    assert google.files[fid]["parents"] == [bin_["id"]]
    patch = [c for c in google.calls if c[0] == "PATCH"][0]
    assert set(patch[2]["removeParents"].split(",")) == {a, b}
    assert patch[2]["addParents"] == bin_["id"]


def test_bin_a_file_already_there_changes_nothing(google, bin_name) -> None:
    binf = google.add_file("Assistant bin", FOLDER)
    fid = google.add_file("Old", parents=(binf,))
    res = _run("gdrive_bin", file_id=fid)
    assert res.success and "already in Assistant bin" in res.content
    assert _writes(google) == []


def test_bin_refuses_a_folder_a_bad_id_and_two_bins(google, bin_name) -> None:
    folder = google.add_file("Projects", FOLDER)
    res = _run("gdrive_bin", file_id=folder)
    assert res.success is False and "is a folder" in res.content
    before = len(google.calls)
    for bad in ("", "short", "../etc/passwd", "a/b/cdefghijkl", "x" * 101, None):
        assert _run("gdrive_bin", file_id=bad).success is False
    assert len(google.calls) == before
    assert "No file" in _run("gdrive_bin", file_id="nofilenofile1").content
    google.add_file("Assistant bin", FOLDER)
    google.add_file("Assistant bin", FOLDER)
    fid = google.add_file("Old")
    res = _run("gdrive_bin", file_id=fid)
    assert res.success is False and "2 folders named" in res.content
    assert _writes(google) == []


def test_bin_refuses_a_file_someone_else_owns(google, bin_name) -> None:
    # Moving a colleague's file out of a shared folder would hide it from them.
    shared = google.add_file("Team", FOLDER)
    fid = google.add_file("Budget", parents=(shared,), owned=False)
    res = _run("gdrive_bin", file_id=fid)
    assert res.success is False and "owned by someone else" in res.content
    assert google.files[fid]["parents"] == [shared]
    assert _writes(google) == []


def test_bin_on_a_readonly_token_says_reconnect_and_calls_nothing(google) -> None:
    fid = google.add_file("Old")
    google.calls.clear()
    set_scope(google, DRIVE_READONLY)
    res = _run("gdrive_bin", file_id=fid)
    assert res.success is False and "Reconnect Google" in res.content
    assert google.calls == []


def test_bin_403_is_the_reconnect_message(google) -> None:
    google.fail_status = 403
    res = _run("gdrive_bin", file_id="abcdefghij1234")
    assert res.success is False and "Reconnect Google" in res.content


# -- calendar_add_event -----------------------------------------------------


def test_add_a_timed_event(google) -> None:
    res = _run(
        "calendar_add_event",
        title="Lunch  with\nteam",
        start="2026-11-03T12:00:00+01:00",
        end="2026-11-03T13:00:00+01:00",
        description="Menu",
        location="Cafe",
    )
    assert res.success and "Added 'Lunch with team'" in res.content
    ((method, url, query, body),) = _writes(google)
    assert (method, query) == ("POST", {"sendUpdates": "none"})
    assert url.endswith("/calendars/primary/events")
    assert body == {
        "summary": "Lunch with team",
        "start": {"dateTime": "2026-11-03T12:00:00+01:00"},
        "end": {"dateTime": "2026-11-03T13:00:00+01:00"},
        "description": "Menu",
        "location": "Cafe",
    }
    assert "attendees" not in body


def test_add_an_all_day_event_and_a_naive_time(google) -> None:
    assert _run(
        "calendar_add_event", title="Away", start="2026-11-03", end="2026-11-03"
    ).success
    body = _writes(google)[0][3]
    assert body["start"] == {"date": "2026-11-03"}
    assert body["end"] == {"date": "2026-11-04"}  # Google's all-day end is exclusive
    assert _run(
        "calendar_add_event",
        title="Call",
        start="2026-11-03T09:00:00",
        end="2026-11-03T09:30:00",
    ).success
    start = datetime.fromisoformat(_writes(google)[1][3]["start"]["dateTime"])
    assert start.utcoffset() is not None  # read in the machine's zone, offset sent
    assert start.replace(tzinfo=None) == datetime(2026, 11, 3, 9, 0)


def test_add_event_refusals_make_no_call(google) -> None:
    ok = {
        "title": "T",
        "start": "2026-11-03T12:00:00+01:00",
        "end": "2026-11-03T13:00:00+01:00",
    }
    bad = [
        {**ok, "end": "2026-11-03T11:00:00+01:00"},  # ends before it starts
        {**ok, "start": "2026-11-03", "end": "2026-11-04T10:00:00+01:00"},  # mixed
        {**ok, "start": "tomorrow"},
        {**ok, "end": ""},
        {**ok, "title": "  "},
        {**ok, "title": "x" * 301},
        {**ok, "description": "d" * 5001},
        {**ok, "location": "l" * 301},
        {**ok, "description": 5},
        {"title": "T", "start": "2026-11-05", "end": "2026-11-04"},
    ]
    for params in bad:
        res = _run("calendar_add_event", **params)
        assert res.success is False, params
    assert google.calls == []


def test_add_event_ignores_attendees_it_is_given(google) -> None:
    res = _run(
        "calendar_add_event",
        title="T",
        start="2026-11-03",
        end="2026-11-04",
        attendees=[{"email": "x@y.example"}],
        sendUpdates="all",
    )
    assert res.success
    ((_, _, query, body),) = _writes(google)
    assert query == {"sendUpdates": "none"} and "attendees" not in body


def test_add_event_without_calendar_scope_or_connection(google) -> None:
    set_scope(google, DRIVE_READONLY)
    res = _run("calendar_add_event", title="T", start="2026-11-03", end="2026-11-04")
    assert res.success is False and "not connected" in res.content
    assert google.calls == []


def test_add_event_403_is_the_reconnect_message(google) -> None:
    google.fail_status = 403
    res = _run("calendar_add_event", title="T", start="2026-11-03", end="2026-11-04")
    assert res.success is False and "reconnect Google Calendar" in res.content


def test_accept_and_decline_are_not_tools() -> None:
    from openjarvis.connectors.gcalendar import GCalendarConnector

    names = {t.name for t in GCalendarConnector().mcp_tools()}
    assert not any("accept" in n or "decline" in n or "delete" in n for n in names)
    assert timedelta  # keep the import used by the timed test above
