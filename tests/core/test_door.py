"""The friend's-website device token: only the door's own address gets it."""

from __future__ import annotations

import pytest

from openjarvis.core.door import door_headers, door_token

DOOR = "https://friend.example"


@pytest.fixture
def signed_in(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", DOOR)


def test_a_call_under_the_door_carries_the_bearer(signed_in):
    for url in (DOOR, f"{DOOR}/", f"{DOOR}/v1", f"{DOOR}/mcp", "HTTPS://FRIEND.example/v1"):
        assert door_headers(url) == {"Authorization": "Bearer pdt_abc"}, url
    assert door_token(f"{DOOR}/v1") == "pdt_abc"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://friend.example.evil.test/v1",
        "https://evil.test/https://friend.example",
        "http://friend.example/v1",
        "https://friend.example:18710/v1",
        "https://other.example/v1",
    ],
)
def test_no_other_address_receives_it(signed_in, url):
    assert door_headers(url) == {}
    assert door_token(url) == ""


def test_a_door_with_a_path_keeps_to_that_path(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", f"{DOOR}/box")
    assert door_headers(f"{DOOR}/box/v1")
    assert door_headers(f"{DOOR}/boxes") == {}
    assert door_headers(f"{DOOR}/v1") == {}


@pytest.mark.parametrize("missing", ["OPENJARVIS_DOOR_TOKEN", "OPENJARVIS_DOOR_URL"])
def test_nothing_is_sent_without_both_values(signed_in, monkeypatch, missing):
    monkeypatch.delenv(missing)
    assert door_headers(f"{DOOR}/v1") == {}


def test_the_env_is_read_when_called(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_DOOR_TOKEN", raising=False)
    assert door_headers(f"{DOOR}/v1") == {}
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_late")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", DOOR)
    assert door_headers(f"{DOOR}/v1") == {"Authorization": "Bearer pdt_late"}
