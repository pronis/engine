"""Discord data package connector — bulk message sync from an official export.

Discord lets any user request a full copy of their account data via
*Settings → Privacy & Safety → Request all of my Data*.  The resulting ZIP
contains a ``Messages`` directory with one folder per channel the user ever
posted in — direct messages, group DMs, and server channels alike.

Point this connector at the unzipped package directory and it yields one
:class:`~openjarvis.connectors._stubs.Document` per channel.

Package layout::

    <export_root>/
        Account/
            user.json                 # account owner (optional)
        Messages/
            index.json                # {channel_id: human readable name}
            c<channel_id>/
                channel.json          # channel id/type/name, guild, recipients
                messages.json         # or messages.csv on older packages

.. important::

   A Discord data package contains **only the messages the account owner
   sent**.  Replies from other participants are not included — Discord does
   not export them.  Documents produced here are therefore a one-sided
   record.  There is no sanctioned API that returns received DMs; a bot can
   backfill server channels it can view (see
   :mod:`openjarvis.channels.discord_channel`), but never DMs.
"""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from openjarvis.connectors._stubs import BaseConnector, Document, SyncStatus
from openjarvis.core.registry import ConnectorRegistry
from openjarvis.tools._stubs import ToolSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Discord has shipped the package with both capitalisations over the years.
_MESSAGES_DIR_NAMES = ("Messages", "messages")
_ACCOUNT_DIR_NAMES = ("Account", "account")

# Per-channel transcript, newest packages first.
_TRANSCRIPT_NAMES = ("messages.json", "messages.csv")

# Channel type ids that represent private conversations rather than guild
# channels.  Discord writes the numeric type in ``channel.json``.
_DM_TYPES = {1, 3}  # 1 = DM, 3 = GROUP_DM


# ---------------------------------------------------------------------------
# Parsing helpers (module level so tests can patch or reuse them)
# ---------------------------------------------------------------------------


def _parse_timestamp(raw: str) -> Optional[datetime]:
    """Parse a Discord export timestamp into a UTC-aware datetime.

    Discord writes ISO 8601, but the fractional-second precision varies:
    exports produced by the newer pipeline carry seven digits, which
    :meth:`datetime.fromisoformat` rejects (it accepts at most six).

    Parameters
    ----------
    raw:
        Timestamp string, e.g. ``"2024-01-15T10:30:00.000+00:00"``.

    Returns
    -------
    datetime or None
        A timezone-aware datetime in UTC, or ``None`` if unparseable.
    """
    text = raw.strip()
    if not text:
        return None

    # Trim over-long fractional seconds: "...:00.0000000+00:00" -> "...:00.000000+00:00"
    dot = text.find(".")
    if dot != -1:
        end = dot + 1
        while end < len(text) and text[end].isdigit():
            end += 1
        if end - (dot + 1) > 6:
            text = text[: dot + 7] + text[end:]

    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        logger.debug("Could not parse Discord timestamp: %r", raw)
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_json(path: Path) -> Any:
    """Read and decode a JSON file, returning ``None`` on any failure.

    ``index.json`` and ``channel.json`` are both optional parts of the
    package, so an absent file is expected and stays silent — only a file
    that exists but cannot be decoded is worth a warning.
    """
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Could not read Discord export file: %s", path)
        return None


def _read_transcript(channel_dir: Path) -> List[Dict[str, str]]:
    """Read a channel's message records from ``messages.json`` or ``messages.csv``.

    Parameters
    ----------
    channel_dir:
        A ``c<channel_id>`` directory inside the package's messages folder.

    Returns
    -------
    list of dict
        Raw message records with Discord's original keys (``ID``,
        ``Timestamp``, ``Contents``, ``Attachments``).  Empty if no
        transcript file is present or it could not be decoded.
    """
    for name in _TRANSCRIPT_NAMES:
        path = channel_dir / name
        if not path.is_file():
            continue

        if path.suffix == ".json":
            data = _read_json(path)
            return data if isinstance(data, list) else []

        try:
            with path.open(encoding="utf-8", errors="replace", newline="") as fh:
                return list(csv.DictReader(fh))
        except OSError:
            logger.warning("Could not read Discord transcript: %s", path)
            return []

    return []


def _record_field(record: Dict[str, str], *names: str) -> str:
    """Return the first present, non-empty value among *names*, case-insensitively."""
    lowered = {k.lower(): v for k, v in record.items() if isinstance(k, str)}
    for name in names:
        value = lowered.get(name.lower())
        if value:
            return str(value)
    return ""


# ---------------------------------------------------------------------------
# DiscordConnector
# ---------------------------------------------------------------------------


@ConnectorRegistry.register("discord")
class DiscordConnector(BaseConnector):
    """Read Discord message history from an official data package.

    Parameters
    ----------
    export_path:
        Path to the unzipped Discord data package directory (the folder that
        contains ``Messages/``).  If empty, no documents are yielded.

    Notes
    -----
    The package only records messages the account owner sent; see the module
    docstring.  ``doc_type`` is ``"message"`` and one Document is produced per
    channel, matching :class:`~openjarvis.connectors.whatsapp.WhatsAppConnector`.
    """

    connector_id = "discord"
    display_name = "Discord"
    auth_type = "filesystem"

    def __init__(self, export_path: str = "") -> None:
        self._export_path = Path(export_path) if export_path else Path("")
        self._items_synced: int = 0
        self._items_total: int = 0
        self._last_sync: Optional[datetime] = None

    # ------------------------------------------------------------------
    # BaseConnector interface
    # ------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Return ``True`` if the export contains at least one channel folder."""
        messages_dir = self._messages_dir()
        if messages_dir is None:
            return False
        return any(d.is_dir() for d in messages_dir.glob("c*"))

    def disconnect(self) -> None:
        """No-op: filesystem connector has nothing to disconnect."""

    def sync(
        self,
        *,
        since: Optional[datetime] = None,
        cursor: Optional[str] = None,  # noqa: ARG002
    ) -> Iterator[Document]:
        """Parse the data package and yield one Document per channel.

        Parameters
        ----------
        since:
            If provided, skip channels whose most recent message predates
            this datetime.  A channel is included if *any* of its messages
            are on or after *since*.
        cursor:
            Not used (included for API compatibility).

        Yields
        ------
        Document
            One document per channel, content being the channel's messages
            as ``"[timestamp] text"`` lines in export order.
        """
        messages_dir = self._messages_dir()
        if messages_dir is None:
            return

        channel_dirs = sorted(d for d in messages_dir.glob("c*") if d.is_dir())
        self._items_total = len(channel_dirs)

        names = self._channel_index(messages_dir)
        author = self._account_name()

        since_utc: Optional[datetime] = None
        if since is not None:
            since_utc = (
                since.replace(tzinfo=timezone.utc) if since.tzinfo is None else since
            )

        synced = 0
        for channel_dir in channel_dirs:
            doc = self._parse_channel(
                channel_dir, names=names, author=author, since=since_utc
            )
            if doc is not None:
                synced += 1
                yield doc

        self._items_synced = synced
        self._last_sync = datetime.now(tz=timezone.utc)

    def sync_status(self) -> SyncStatus:
        """Return sync progress from the most recent :meth:`sync` call."""
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            items_total=self._items_total,
            last_sync=self._last_sync,
        )

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose two MCP tool specs for real-time Discord queries."""
        return [
            ToolSpec(
                name="discord_search_messages",
                description=(
                    "Search the Discord data package for messages matching a "
                    "keyword. Only messages the account owner sent are present."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query string",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of messages to return",
                            "default": 20,
                        },
                    },
                    "required": ["query"],
                },
                category="knowledge",
            ),
            ToolSpec(
                name="discord_get_channel",
                description=(
                    "Retrieve the message history for one Discord channel by "
                    "name (a DM recipient, group DM, or '#channel' in a server)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "channel_name": {
                            "type": "string",
                            "description": (
                                "Channel name as shown in the export index, "
                                "e.g. 'Direct Message with Alice' or '#general'"
                            ),
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of messages to return",
                            "default": 50,
                        },
                    },
                    "required": ["channel_name"],
                },
                category="knowledge",
            ),
        ]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _messages_dir(self) -> Optional[Path]:
        """Locate the package's messages directory, or ``None`` if absent."""
        if not self._export_path or not self._export_path.is_dir():
            return None
        for name in _MESSAGES_DIR_NAMES:
            candidate = self._export_path / name
            if candidate.is_dir():
                return candidate
        return None

    def _channel_index(self, messages_dir: Path) -> Dict[str, str]:
        """Load ``index.json`` mapping channel ids to human-readable names."""
        data = _read_json(messages_dir / "index.json")
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if v}

    def _account_name(self) -> str:
        """Return the export owner's username, or an empty string if unknown."""
        if not self._export_path:
            return ""
        for name in _ACCOUNT_DIR_NAMES:
            data = _read_json(self._export_path / name / "user.json")
            if isinstance(data, dict):
                return str(data.get("username") or data.get("global_name") or "")
        return ""

    def _parse_channel(
        self,
        channel_dir: Path,
        *,
        names: Dict[str, str],
        author: str,
        since: Optional[datetime] = None,
    ) -> Optional[Document]:
        """Parse one ``c<channel_id>`` folder into a Document.

        Returns ``None`` when the folder holds no usable messages, or when
        every message predates *since*.
        """
        records = _read_transcript(channel_dir)
        if not records:
            return None

        meta = _read_json(channel_dir / "channel.json")
        meta = meta if isinstance(meta, dict) else {}

        # Folder name is "c<channel_id>"; channel.json is authoritative when present.
        channel_id = str(meta.get("id") or channel_dir.name.lstrip("cC"))
        title = self._channel_title(channel_id, meta, names)

        lines: List[str] = []
        earliest: Optional[datetime] = None
        latest: Optional[datetime] = None

        for record in records:
            if not isinstance(record, dict):
                continue

            text = _record_field(record, "Contents", "content")
            attachments = _record_field(record, "Attachments", "attachments")
            if not text and not attachments:
                continue

            dt = _parse_timestamp(_record_field(record, "Timestamp", "timestamp"))
            if dt is not None:
                if earliest is None or dt < earliest:
                    earliest = dt
                if latest is None or dt > latest:
                    latest = dt

            ts_label = dt.strftime("%Y-%m-%d %H:%M") if dt else "unknown"
            body = text or f"<attachment> {attachments}"
            if text and attachments:
                body = f"{text} <attachment> {attachments}"
            lines.append(f"[{ts_label}] {body}")

        if not lines:
            return None

        if since is not None and latest is not None and latest < since:
            return None

        guild = meta.get("guild") if isinstance(meta.get("guild"), dict) else {}
        recipients = meta.get("recipients")

        return Document(
            doc_id=f"discord:{channel_id}",
            source="discord",
            doc_type="message",
            # Blank-line separated: SemanticChunker's "message" strategy splits
            # on "\n\n", so a single-newline join would make the whole channel
            # one unsplittable chunk.
            content="\n\n".join(lines),
            title=title,
            author=author,
            participants=(
                [str(r) for r in recipients] if isinstance(recipients, list) else []
            ),
            timestamp=earliest or datetime.now(tz=timezone.utc),
            thread_id=channel_id,
            metadata={
                "channel_id": channel_id,
                "channel_type": meta.get("type"),
                "guild_name": str(guild.get("name", "")) if guild else "",
                "is_dm": self._is_dm(meta, title),
                "message_count": len(lines),
                "export_dir": str(channel_dir),
                # Discord exports only the owner's own messages.
                "one_sided": True,
            },
        )

    def _channel_title(
        self, channel_id: str, meta: Dict[str, Any], names: Dict[str, str]
    ) -> str:
        """Build a readable channel title from the index or channel metadata."""
        if channel_id in names:
            return names[channel_id]

        name = str(meta.get("name") or "")
        guild = meta.get("guild") if isinstance(meta.get("guild"), dict) else {}
        guild_name = str(guild.get("name", "")) if guild else ""

        if name and guild_name:
            return f"{guild_name} #{name}"
        if name:
            return name
        return f"Channel {channel_id}"

    def _is_dm(self, meta: Dict[str, Any], title: str) -> bool:
        """Return ``True`` if this channel is a DM or group DM.

        Prefers the numeric ``type`` from ``channel.json``; older packages
        omit it, so fall back to the index title Discord generates.
        """
        channel_type = meta.get("type")
        if isinstance(channel_type, int):
            return channel_type in _DM_TYPES
        return title.startswith("Direct Message with")


__all__ = ["DiscordConnector"]
