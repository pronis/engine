"""Google Drive connector — bulk file sync via the Drive REST API v3.

Uses OAuth 2.0 tokens stored locally (see :mod:`openjarvis.connectors.oauth`).
All network calls are isolated in module-level functions (``_gdrive_api_*``)
to make them trivially mockable in tests.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

import httpx

from openjarvis.connectors._stubs import BaseConnector, Document, SyncStatus
from openjarvis.connectors.google_auth import GoogleRefused, call_with_refresh
from openjarvis.connectors.oauth import (
    GOOGLE_ALL_SCOPES,
    GOOGLE_DRIVE_SCOPE,
    build_google_auth_url,
    delete_tokens,
    google_connected,
    load_tokens,
    resolve_google_credentials,
    save_tokens,
)
from openjarvis.core.config import DEFAULT_CONFIG_DIR
from openjarvis.core.registry import ConnectorRegistry
from openjarvis.tools._stubs import ToolSpec

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_GDRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
_GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_DEFAULT_CREDENTIALS_PATH = str(DEFAULT_CONFIG_DIR / "connectors" / "gdrive.json")
# Drive ids are letters, digits, "_" and "-"; anything else never reaches a URL.
_GDRIVE_ID_RE = re.compile(r"[A-Za-z0-9_-]{10,100}")
_FOLDER_MIME = "application/vnd.google-apps.folder"
# Read-tool caps: the output goes into a small local model's context.
_READ_MAX_RESULTS = 25
_READ_MAX_QUERY = 500
_READ_DOC_CAP = 20_000
_READ_NAME_CAP = 300
_FILE_TYPES = {
    "document": "application/vnd.google-apps.document",
    "spreadsheet": "application/vnd.google-apps.spreadsheet",
    "presentation": "application/vnd.google-apps.presentation",
}
# A query that already speaks Drive's own syntax (name contains '...') is
# passed on as is; plain words become a full-text search.
_DRIVE_Q_RE = re.compile(
    r"\b(name|fullText|mimeType|modifiedTime|createdTime|starred|sharedWithMe)\b"
    r"\s*(=|!=|contains|<|>)|\bin\s+parents\b"
)

# Map from Google Workspace MIME types to export MIME types
_EXPORT_MIME_MAP: Dict[str, str] = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}

# ---------------------------------------------------------------------------
# Module-level API functions (easy to patch in tests)
# ---------------------------------------------------------------------------


def _gdrive_api_list_files(
    token: str,
    *,
    page_token: Optional[str] = None,
    query: Optional[str] = None,
    page_size: int = 100,
) -> Dict[str, Any]:
    """Call the Drive ``files.list`` endpoint.

    Parameters
    ----------
    token:
        OAuth access token.
    page_token:
        Pagination token from a previous response's ``nextPageToken``.
    query:
        Drive ``q`` filter (e.g. ``"trashed = false"``); none lists everything.
    page_size:
        Files per page.

    Returns
    -------
    dict
        Raw API response containing ``files`` list and optional
        ``nextPageToken``.
    """
    _fields = "nextPageToken,files(id,name,mimeType,modifiedTime,owners,webViewLink)"
    params: Dict[str, Any] = {
        "fields": _fields,
        "pageSize": page_size,
        "orderBy": "modifiedTime desc",
    }
    if query:
        params["q"] = query
    if page_token:
        params["pageToken"] = page_token

    resp = httpx.get(
        f"{_GDRIVE_API_BASE}/files",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdrive_api_export(token: str, file_id: str, mime_type: str) -> str:
    """Export a Google Workspace file as plain text or CSV.

    Parameters
    ----------
    token:
        OAuth access token.
    file_id:
        The Drive file ID to export.
    mime_type:
        The target MIME type for the export (e.g. ``"text/plain"``).

    Returns
    -------
    str
        Exported file content as a string.
    """
    resp = httpx.get(
        f"{_GDRIVE_API_BASE}/files/{file_id}/export",
        headers={"Authorization": f"Bearer {token}"},
        params={"mimeType": mime_type},
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.text


def _gdrive_api_get_file(token: str, file_id: str) -> Dict[str, Any]:
    """Call ``files.get`` for the fields the tools decide on."""
    resp = httpx.get(
        f"{_GDRIVE_API_BASE}/files/{file_id}",
        headers={"Authorization": f"Bearer {token}"},
        params={"fields": "id,name,mimeType,parents"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _q_quote(value: str) -> str:
    """A string literal for a Drive ``q`` expression."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _fold(value: Any, cap: int = _READ_NAME_CAP) -> str:
    """Untrusted text on one line, capped (a file name must not add lines)."""
    return " ".join(str(value).split())[:cap]


# ---------------------------------------------------------------------------
# GDriveConnector
# ---------------------------------------------------------------------------


@ConnectorRegistry.register("gdrive")
class GDriveConnector(BaseConnector):
    """Connector that syncs files from Google Drive via the REST API v3.

    Authentication is handled through Google OAuth 2.0.  Tokens are stored
    locally in a JSON credentials file.

    Parameters
    ----------
    credentials_path:
        Path to the JSON file where OAuth tokens are stored.  Defaults to
        ``~/.openjarvis/connectors/gdrive.json``.
    """

    connector_id = "gdrive"
    display_name = "Google Drive"
    auth_type = "oauth"

    def __init__(self, credentials_path: str = "") -> None:
        self._credentials_path = resolve_google_credentials(
            credentials_path or _DEFAULT_CREDENTIALS_PATH
        )
        self._items_synced: int = 0
        self._items_total: int = 0
        self._last_sync: Optional[datetime] = None
        self._last_cursor: Optional[str] = None

    # ------------------------------------------------------------------
    # BaseConnector interface
    # ------------------------------------------------------------------

    def is_connected(self) -> bool:
        """Return ``True`` if the credentials carry an access token for this scope."""
        # A token granted only drive.readonly (connected before drive was
        # asked) still reads; saving and binning say to reconnect.
        return any(
            google_connected(self._credentials_path, s)
            for s in (GOOGLE_DRIVE_SCOPE, _GDRIVE_SCOPE)
        )

    def disconnect(self) -> None:
        """Delete the stored credentials file."""
        delete_tokens(self._credentials_path)

    def auth_url(self) -> str:
        """Return a Google OAuth consent URL requesting ``drive.readonly`` scope."""
        tokens = load_tokens(self._credentials_path)
        client_id = ""
        if tokens:
            client_id = tokens.get("client_id", "")
        if not client_id:
            return "https://console.cloud.google.com/apis/credentials"
        return build_google_auth_url(
            client_id=client_id,
            scopes=GOOGLE_ALL_SCOPES,
        )

    def handle_callback(self, code: str) -> None:
        """Handle the OAuth callback.

        If *code* looks like a ``client_id:client_secret`` pair (containing
        ``.apps.googleusercontent.com``), persist the client credentials only.
        The actual browser consent + code→token exchange is owned by the
        in-process server flow (``/v1/connectors/{id}/oauth/start`` →
        ``/oauth/callback``), which writes the real ``access_token`` to every
        Google credential file.

        Previously this spawned a daemon thread that popped a browser and ran
        its own ``localhost:8789`` callback server; that thread failed silently
        in the bundled desktop context, so the connector never gained an access
        token and never appeared in Data Sources (issue #512). The background
        flow is intentionally removed here.

        Any other *code* is treated as a raw token / auth code.
        """
        code = code.strip()
        # A pasted client_id:client_secret pair is the app registration, not a
        # completed credential — persist it and let the server flow finish auth.
        if ":" in code and ".apps.googleusercontent.com" in code:
            client_id, client_secret = code.split(":", 1)
            save_tokens(
                self._credentials_path,
                {
                    "client_id": client_id.strip(),
                    "client_secret": client_secret.strip(),
                },
            )
        else:
            # Raw token or auth code
            save_tokens(self._credentials_path, {"token": code})

    def sync(
        self,
        *,
        since: Optional[datetime] = None,  # noqa: ARG002 — reserved for future use
        cursor: Optional[str] = None,
    ) -> Iterator[Document]:
        """Yield :class:`Document` objects for Google Drive files.

        Paginates through the files.list API.  Google Workspace files
        (Docs, Sheets, Slides) are exported as plain text or CSV.
        Non-exportable files are stored as metadata-only documents.

        Parameters
        ----------
        since:
            Not yet used (Drive API filtering is done server-side).
        cursor:
            ``nextPageToken`` from a previous sync to resume pagination.
        """
        tokens = load_tokens(self._credentials_path)
        if not tokens:
            return
        if not tokens.get("access_token") and not tokens.get("token"):
            return

        page_token: Optional[str] = cursor
        synced = 0

        while True:
            list_resp = call_with_refresh(
                _gdrive_api_list_files, self._credentials_path, page_token=page_token
            )
            files: List[Dict[str, Any]] = list_resp.get("files", [])

            for file_meta in files:
                file_id: str = file_meta.get("id", "")
                if not file_id:
                    continue

                name: str = file_meta.get("name", "")
                mime_type: str = file_meta.get("mimeType", "")
                web_view_link: Optional[str] = file_meta.get("webViewLink")

                # Determine author from first owner
                owners: List[Dict[str, str]] = file_meta.get("owners", [])
                author: str = owners[0].get("displayName", "") if owners else ""

                # Export Google Workspace types; store metadata for others
                export_mime = _EXPORT_MIME_MAP.get(mime_type)
                if export_mime is not None:
                    try:
                        content = call_with_refresh(
                            _gdrive_api_export,
                            self._credentials_path,
                            file_id,
                            export_mime,
                        )
                    except Exception:  # noqa: BLE001
                        content = f"[File: {name}] ({mime_type})"
                else:
                    content = f"[File: {name}] ({mime_type})"

                doc = Document(
                    doc_id=f"gdrive:{file_id}",
                    source="gdrive",
                    doc_type="document",
                    content=content,
                    title=name,
                    author=author,
                    url=web_view_link,
                    metadata={
                        "file_id": file_id,
                        "mime_type": mime_type,
                    },
                )
                synced += 1
                yield doc

            next_page: Optional[str] = list_resp.get("nextPageToken")
            if not next_page:
                self._last_cursor = None
                break
            page_token = next_page
            self._last_cursor = next_page

        self._items_synced = synced
        self._last_sync = datetime.now()

    def sync_status(self) -> SyncStatus:
        """Return sync progress from the most recent :meth:`sync` call."""
        return SyncStatus(
            state="idle",
            items_synced=self._items_synced,
            last_sync=self._last_sync,
            cursor=self._last_cursor,
        )

    # ------------------------------------------------------------------
    # Read tools (GET endpoints only)
    # ------------------------------------------------------------------

    def _read_guard(self) -> None:
        if not self.is_connected():
            raise GoogleRefused(
                "Google Drive is not connected. Connect Google with Google "
                "sign-in first."
            )

    @staticmethod
    def _format_file(f: Dict[str, Any]) -> str:
        kind = {v: k for k, v in _FILE_TYPES.items()}.get(f.get("mimeType", ""))
        kind = kind or ("folder" if f.get("mimeType") == _FOLDER_MIME else "file")
        return (
            f"id: {_fold(f.get('id', ''), 100)}  type: {kind}  "
            f"modified: {_fold(f.get('modifiedTime', ''), 40)}\n"
            f"Name: {_fold(f.get('name', ''))}\n"
            f"Link: {_fold(f.get('webViewLink', ''), 300)}"
        )

    def _list(self, q: str, max_results: Any) -> str:
        try:
            limit = max(1, min(_READ_MAX_RESULTS, int(max_results)))
        except (TypeError, ValueError):
            raise GoogleRefused("max_results must be an integer.") from None
        self._read_guard()
        files = call_with_refresh(
            _gdrive_api_list_files,
            self._credentials_path,
            query=q,
            page_size=limit,
        ).get("files", [])[:limit]
        if not files:
            return "No files found."
        return f"{len(files)} file(s):\n\n" + "\n\n".join(
            self._format_file(f) for f in files
        )

    def search(self, *, query: str, max_results: Any = 20) -> str:
        """Files matching *query*: Drive's own ``q`` syntax, or plain words."""
        if not isinstance(query, str) or not query.strip():
            raise GoogleRefused("Give a non-empty search query.")
        if len(query) > _READ_MAX_QUERY:
            raise GoogleRefused(f"The query is over {_READ_MAX_QUERY} characters.")
        text = query.strip()
        clauses = ["trashed = false"]
        # The tool description promises ``type:document``: Drive has no such operator.
        kind = re.search(r"\btype:(\w+)", text)
        if kind and kind.group(1) in _FILE_TYPES:
            clauses.append(f"mimeType = {_q_quote(_FILE_TYPES[kind.group(1)])}")
            text = (text[: kind.start()] + text[kind.end() :]).strip()
        if text:
            clauses.append(
                f"({text})"
                if _DRIVE_Q_RE.search(text)
                else f"fullText contains {_q_quote(text)}"
            )
        return self._list(" and ".join(clauses), max_results)

    def list_recent(self, *, file_type: str = "", max_results: Any = 20) -> str:
        """Most recently modified files, optionally of one Google Workspace type."""
        clauses = ["trashed = false"]
        if file_type:
            if file_type not in _FILE_TYPES:
                raise GoogleRefused(
                    "file_type must be one of: " + ", ".join(_FILE_TYPES) + "."
                )
            clauses.append(f"mimeType = {_q_quote(_FILE_TYPES[file_type])}")
        return self._list(" and ".join(clauses), max_results)

    def get_document(self, *, file_id: str) -> str:
        """The text of one Google Doc, Sheet (CSV) or Slides file, cut at 20,000."""
        if not isinstance(file_id, str) or not _GDRIVE_ID_RE.fullmatch(file_id):
            raise GoogleRefused(f"Not a valid Drive file id: {str(file_id)[:40]!r}.")
        self._read_guard()
        try:
            meta = call_with_refresh(
                _gdrive_api_get_file, self._credentials_path, file_id
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise GoogleRefused(f"No file {file_id}.") from exc
            raise
        export = _EXPORT_MIME_MAP.get(meta.get("mimeType", ""))
        if export is None:
            raise GoogleRefused(
                f"{_fold(meta.get('name', ''))!r} is not a Google Doc, Sheet or "
                "Slides file, so its text cannot be read."
            )
        text = call_with_refresh(
            _gdrive_api_export, self._credentials_path, file_id, export
        ).strip()
        if len(text) > _READ_DOC_CAP:
            text = text[:_READ_DOC_CAP] + f"\n[... cut at {_READ_DOC_CAP} chars]"
        return f"Name: {_fold(meta.get('name', ''))}\n\n{text}"

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose three MCP tool specs for real-time Google Drive queries."""
        return [
            ToolSpec(
                name="gdrive_search_files",
                description=(
                    "Search Google Drive files using a query string. "
                    "Supports Drive search operators "
                    "(e.g. 'name contains \"report\" type:document')."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Drive search query",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of files to return",
                            "default": 20,
                        },
                    },
                    "required": ["query"],
                },
                category="productivity",
            ),
            ToolSpec(
                name="gdrive_get_document",
                description=(
                    "Retrieve the full text content of a Google Drive"
                    " document by file ID."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "file_id": {
                            "type": "string",
                            "description": "Google Drive file ID",
                        },
                    },
                    "required": ["file_id"],
                },
                category="productivity",
            ),
            ToolSpec(
                name="gdrive_list_recent",
                description=(
                    "List recently modified Google Drive files, "
                    "optionally filtered by file type."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "file_type": {
                            "type": "string",
                            "description": (
                                "Filter by Google Workspace type: "
                                "'document', 'spreadsheet', or 'presentation'"
                            ),
                            "default": "",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of files to return",
                            "default": 20,
                        },
                    },
                    "required": [],
                },
                category="productivity",
            ),
        ]
