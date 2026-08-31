"""Tests for the Discord data package connector."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from openjarvis.connectors.discord_connector import DiscordConnector, _parse_timestamp
from openjarvis.core.registry import ConnectorRegistry

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_package(root: Path, *, username: str = "alexandre") -> Path:
    """Create the skeleton of a Discord data package and return the Messages dir."""
    account = root / "Account"
    account.mkdir(parents=True, exist_ok=True)
    (account / "user.json").write_text(
        json.dumps({"username": username}), encoding="utf-8"
    )

    messages = root / "Messages"
    messages.mkdir(parents=True, exist_ok=True)
    return messages


def _write_channel(
    messages: Path,
    channel_id: str,
    records: List[Dict[str, str]],
    *,
    meta: Dict[str, Any] | None = None,
    fmt: str = "json",
) -> Path:
    """Write one ``c<channel_id>`` folder with metadata and a transcript."""
    channel_dir = messages / f"c{channel_id}"
    channel_dir.mkdir(parents=True, exist_ok=True)

    if meta is not None:
        (channel_dir / "channel.json").write_text(json.dumps(meta), encoding="utf-8")

    if fmt == "json":
        (channel_dir / "messages.json").write_text(
            json.dumps(records), encoding="utf-8"
        )
    else:
        path = channel_dir / "messages.csv"
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh, fieldnames=["ID", "Timestamp", "Contents", "Attachments"]
            )
            writer.writeheader()
            writer.writerows(records)

    return channel_dir


def _record(
    msg_id: str, ts: str, contents: str, attachments: str = ""
) -> Dict[str, str]:
    """Build a single export message record in Discord's own key casing."""
    return {
        "ID": msg_id,
        "Timestamp": ts,
        "Contents": contents,
        "Attachments": attachments,
    }


_ALICE = [
    _record("1", "2024-01-15T10:30:00+00:00", "Hey, are we still on for Friday?"),
    _record("2", "2024-01-15T10:32:00+00:00", "Cool, see you then."),
]

_GENERAL = [
    _record("10", "2024-03-20T09:00:00+00:00", "Morning all"),
    _record("11", "2024-03-20T09:05:00+00:00", "Pushed the fix", "https://cdn/x.png"),
]

_OLD = [
    _record("20", "2023-06-10T15:00:00+00:00", "This is from last year."),
]


# ---------------------------------------------------------------------------
# Test 1: JSON transcript → one Document per channel
# ---------------------------------------------------------------------------


def test_parse_json_transcript(tmp_path: Path) -> None:
    """A JSON transcript becomes one Document with the expected fields."""
    messages = _write_package(tmp_path)
    _write_channel(
        messages,
        "111",
        _ALICE,
        meta={"id": "111", "type": 1, "recipients": ["222"]},
    )
    (messages / "index.json").write_text(
        json.dumps({"111": "Direct Message with Alice"}), encoding="utf-8"
    )

    docs = list(DiscordConnector(export_path=str(tmp_path)).sync())

    assert len(docs) == 1
    doc = docs[0]
    assert doc.doc_id == "discord:111"
    assert doc.source == "discord"
    assert doc.doc_type == "message"
    assert doc.title == "Direct Message with Alice"
    assert doc.author == "alexandre"
    assert doc.thread_id == "111"
    assert doc.participants == ["222"]
    assert "still on for Friday" in doc.content
    assert doc.timestamp == datetime(2024, 1, 15, 10, 30, tzinfo=timezone.utc)
    assert doc.metadata["is_dm"] is True
    assert doc.metadata["message_count"] == 2
    assert doc.metadata["one_sided"] is True


# ---------------------------------------------------------------------------
# Test 2: CSV transcripts (older packages) parse identically
# ---------------------------------------------------------------------------


def test_parse_csv_transcript(tmp_path: Path) -> None:
    """An older messages.csv transcript yields the same Document shape."""
    messages = _write_package(tmp_path)
    _write_channel(messages, "111", _ALICE, meta={"id": "111", "type": 1}, fmt="csv")

    docs = list(DiscordConnector(export_path=str(tmp_path)).sync())

    assert len(docs) == 1
    assert docs[0].metadata["message_count"] == 2
    assert "see you then" in docs[0].content


# ---------------------------------------------------------------------------
# Test 3: Guild channels get a "Server #channel" title and are not DMs
# ---------------------------------------------------------------------------


def test_guild_channel_title_and_dm_flag(tmp_path: Path) -> None:
    """A server channel is titled '<guild> #<name>' and flagged as not a DM."""
    messages = _write_package(tmp_path)
    _write_channel(
        messages,
        "333",
        _GENERAL,
        meta={
            "id": "333",
            "type": 0,
            "name": "general",
            "guild": {"id": "9", "name": "Testing Guild"},
        },
    )

    doc = next(iter(DiscordConnector(export_path=str(tmp_path)).sync()))

    assert doc.title == "Testing Guild #general"
    assert doc.metadata["guild_name"] == "Testing Guild"
    assert doc.metadata["is_dm"] is False
    # Attachment-only context is preserved alongside the message text.
    assert "https://cdn/x.png" in doc.content


# ---------------------------------------------------------------------------
# Test 4: since filter drops channels whose latest message is older
# ---------------------------------------------------------------------------


def test_since_filter_skips_stale_channels(tmp_path: Path) -> None:
    """Channels with no message on or after *since* are skipped entirely."""
    messages = _write_package(tmp_path)
    _write_channel(messages, "111", _ALICE, meta={"id": "111", "type": 1})
    _write_channel(messages, "999", _OLD, meta={"id": "999", "type": 1})

    conn = DiscordConnector(export_path=str(tmp_path))
    docs = list(conn.sync(since=datetime(2024, 1, 1, tzinfo=timezone.utc)))

    assert [d.doc_id for d in docs] == ["discord:111"]
    # items_total counts every channel folder; items_synced counts what passed.
    assert conn.sync_status().items_total == 2
    assert conn.sync_status().items_synced == 1


# ---------------------------------------------------------------------------
# Test 5: is_connected reflects package presence
# ---------------------------------------------------------------------------


def test_is_connected(tmp_path: Path) -> None:
    """is_connected is False without a package, True once a channel exists."""
    assert DiscordConnector().is_connected() is False
    assert DiscordConnector(export_path=str(tmp_path)).is_connected() is False

    messages = _write_package(tmp_path)
    assert DiscordConnector(export_path=str(tmp_path)).is_connected() is False

    _write_channel(messages, "111", _ALICE, meta={"id": "111", "type": 1})
    assert DiscordConnector(export_path=str(tmp_path)).is_connected() is True


# ---------------------------------------------------------------------------
# Test 6: an absent or empty package yields nothing rather than raising
# ---------------------------------------------------------------------------


def test_missing_package_yields_nothing(tmp_path: Path) -> None:
    """A missing export path produces no documents and no exception."""
    assert list(DiscordConnector().sync()) == []
    assert list(DiscordConnector(export_path=str(tmp_path / "nope")).sync()) == []

    # A channel folder with an unreadable transcript is skipped, not fatal.
    messages = _write_package(tmp_path)
    (messages / "c777").mkdir()
    (messages / "c777" / "messages.json").write_text("{not json", encoding="utf-8")
    assert list(DiscordConnector(export_path=str(tmp_path)).sync()) == []


# ---------------------------------------------------------------------------
# Test 7: timestamps with seven fractional digits still parse
# ---------------------------------------------------------------------------


def test_parse_timestamp_precision() -> None:
    """Over-long fractional seconds are truncated rather than rejected."""
    dt = _parse_timestamp("2026-01-01T12:00:00.0000000+00:00")
    assert dt == datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    # Naive timestamps are assumed UTC; junk returns None.
    assert _parse_timestamp("2024-01-15 10:30:00") == datetime(
        2024, 1, 15, 10, 30, tzinfo=timezone.utc
    )
    assert _parse_timestamp("not a date") is None
    assert _parse_timestamp("") is None


# ---------------------------------------------------------------------------
# Test 8: the connector is discoverable through the registry
# ---------------------------------------------------------------------------


def test_registered_in_connector_registry() -> None:
    """The connector self-registers under the 'discord' key."""
    # The autouse conftest fixture clears registries, so re-register here.
    ConnectorRegistry.register_value("discord", DiscordConnector)
    assert ConnectorRegistry.contains("discord")
    assert ConnectorRegistry.get("discord") is DiscordConnector

    conn = ConnectorRegistry.create("discord", export_path="")
    assert isinstance(conn, DiscordConnector)
    assert conn.connector_id == "discord"
    assert conn.auth_type == "filesystem"
    assert {t.name for t in conn.mcp_tools()} == {
        "discord_search_messages",
        "discord_get_channel",
    }
