"""Google Drive connector — bulk file sync via the Drive REST API v3.

Uses OAuth 2.0 tokens stored locally (see :mod:`openjarvis.connectors.oauth`).
All network calls are isolated in module-level functions (``_gdrive_api_*``)
to make them trivially mockable in tests.
"""

from __future__ import annotations

import json
import re
import uuid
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
    scope_granted,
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
_DOC_MIME = "application/vnd.google-apps.document"
_GDRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
_GDOCS_API_BASE = "https://docs.googleapis.com/v1/documents"
# Text, find and replace limits of the two Doc edits (the model's context).
_EDIT_MAX_TEXT = 20_000
_SAVE_MAX_NAME = 300
_SAVE_MAX_TEXT = 200_000
_RECONNECT_MSG = (
    "Google Drive was connected for reading only. Reconnect Google to allow "
    "saving documents and moving files to the bin."
)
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
        params={"fields": "id,name,mimeType,parents,ownedByMe,shared"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdrive_api_create_doc(
    token: str, name: str, text: str, parent_id: str = ""
) -> Dict[str, Any]:
    """Create one NEW Google Doc from plain text (multipart upload, POST only)."""
    meta: Dict[str, Any] = {"name": name, "mimeType": _DOC_MIME}
    if parent_id:
        meta["parents"] = [parent_id]
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(meta)}\r\n"
        f"--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n"
        f"{text}\r\n--{boundary}--\r\n"
    ).encode("utf-8")
    resp = httpx.post(
        _GDRIVE_UPLOAD_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/related; boundary={boundary}",
        },
        params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
        content=body,
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdrive_api_create_folder(token: str, name: str) -> Dict[str, Any]:
    """Create the bin folder at the Drive root: the only folder ever created."""
    resp = httpx.post(
        f"{_GDRIVE_API_BASE}/files",
        headers={"Authorization": f"Bearer {token}"},
        params={"fields": "id,name"},
        json={"name": name, "mimeType": _FOLDER_MIME, "parents": ["root"]},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdrive_api_move(
    token: str, file_id: str, add_parent: str, remove_parents: List[str]
) -> Dict[str, Any]:
    """``files.update`` that only changes parents (no body, no ``trashed``)."""
    params: Dict[str, Any] = {"addParents": add_parent, "fields": "id,parents"}
    if remove_parents:
        params["removeParents"] = ",".join(remove_parents)
    resp = httpx.patch(
        f"{_GDRIVE_API_BASE}/files/{file_id}",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        json={},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdocs_api_get(token: str, doc_id: str, **params: Any) -> Dict[str, Any]:
    """``documents.get``; *params* may narrow it (``fields``) or widen it (tabs)."""
    resp = httpx.get(
        f"{_GDOCS_API_BASE}/{doc_id}",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _gdocs_api_batch_update(
    token: str, doc_id: str, requests: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """``documents.batchUpdate``; the callers send only insertText/replaceAllText."""
    resp = httpx.post(
        f"{_GDOCS_API_BASE}/{doc_id}:batchUpdate",
        headers={"Authorization": f"Bearer {token}"},
        json={"requests": requests},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def _doc_texts(doc: Dict[str, Any]) -> List[str]:
    """Every text segment ``replaceAllText`` can reach: body, headers, footers and
    footnotes of every tab (it applies to all tabs when none are named)."""

    def walk(content: List[Dict[str, Any]]) -> str:
        out = []
        for el in content:
            for pe in (el.get("paragraph") or {}).get("elements", []):
                out.append((pe.get("textRun") or {}).get("content", ""))
            for row in (el.get("table") or {}).get("tableRows", []):
                for cell in row.get("tableCells", []):
                    out.append(walk(cell.get("content", [])))
            out.append(walk((el.get("tableOfContents") or {}).get("content", [])))
        return "".join(out)

    def tabs(nodes: List[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
        for t in nodes:
            yield t.get("documentTab") or {}
            yield from tabs(t.get("childTabs", []))

    segments: List[str] = []
    for tab in tabs(doc.get("tabs") or [{"documentTab": doc}]):
        segments.append(walk((tab.get("body") or {}).get("content", [])))
        for kind in ("headers", "footers", "footnotes"):
            for part in (tab.get(kind) or {}).values():
                segments.append(walk(part.get("content", [])))
    return segments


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

    def _file_meta(self, file_id: str) -> Dict[str, Any]:
        try:
            return call_with_refresh(
                _gdrive_api_get_file, self._credentials_path, file_id
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise GoogleRefused(f"No file {file_id}.") from exc
            raise

    def get_document(self, *, file_id: str) -> str:
        """The text of one Google Doc, Sheet (CSV) or Slides file, cut at 20,000."""
        if not isinstance(file_id, str) or not _GDRIVE_ID_RE.fullmatch(file_id):
            raise GoogleRefused(f"Not a valid Drive file id: {str(file_id)[:40]!r}.")
        self._read_guard()
        meta = self._file_meta(file_id)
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
    # Write tools: create a new Doc, move a file to the bin. Nothing here
    # edits, overwrites, trashes or deletes: the only requests are a create,
    # a parents-only update, and the reads that find folders.
    # ------------------------------------------------------------------

    def _write_guard(self) -> None:
        self._read_guard()
        if not scope_granted(
            load_tokens(self._credentials_path) or {}, GOOGLE_DRIVE_SCOPE
        ):
            raise GoogleRefused(_RECONNECT_MSG)

    def _folders_named(self, name: str, *, at_root: bool) -> List[Dict[str, Any]]:
        q = (
            f"mimeType = {_q_quote(_FOLDER_MIME)} and trashed = false "
            f"and name = {_q_quote(name)}"
        )
        if at_root:
            q += " and 'root' in parents"
        return call_with_refresh(
            _gdrive_api_list_files,
            self._credentials_path,
            query=q,
            page_size=10,
        ).get("files", [])

    @staticmethod
    def _bin_folder_name() -> str:
        # Read when called, not at import: a setting, with a safe default.
        from openjarvis.core.config import load_config

        name = " ".join(str(load_config().tools.gdrive.bin_folder).split())
        return name[:_SAVE_MAX_NAME] or "Assistant bin"

    def save(self, *, name: str, text: str, folder: str = "") -> str:
        """Create a NEW Google Doc; never touches an existing file.

        *folder* is the name of an existing folder: none or several matches
        refuse, and a folder is never created here.
        """
        if not isinstance(name, str) or not name.strip():
            raise GoogleRefused("Give a name for the document.")
        if not isinstance(text, str) or not text.strip():
            raise GoogleRefused("Give the text to save.")
        name = " ".join(name.split())
        if len(name) > _SAVE_MAX_NAME or len(text) > _SAVE_MAX_TEXT:
            raise GoogleRefused(
                f"The name is limited to {_SAVE_MAX_NAME} characters and the text "
                f"to {_SAVE_MAX_TEXT}."
            )
        if not isinstance(folder, str) or len(folder) > _SAVE_MAX_NAME:
            raise GoogleRefused("The folder must be the name of an existing folder.")
        folder = " ".join(folder.split())
        self._write_guard()
        try:
            parent = ""
            if folder:
                found = self._folders_named(folder, at_root=False)
                if not found:
                    raise GoogleRefused(
                        f"No folder named {folder!r}; folders are never created. "
                        "Save without a folder, or ask for an existing one."
                    )
                if len(found) > 1:
                    raise GoogleRefused(
                        f"{len(found)} folders are named {folder!r}; name a "
                        "folder that is unique."
                    )
                parent = found[0]["id"]
            doc = call_with_refresh(
                _gdrive_api_create_doc, self._credentials_path, name, text, parent
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GoogleRefused(_RECONNECT_MSG) from exc
            raise
        where = f" in {folder}" if folder else ""
        return (
            f"Saved a new Google Doc {_fold(doc.get('name', name))!r}{where}.\n"
            f"id: {_fold(doc.get('id', ''), 100)}\n"
            f"Link: {_fold(doc.get('webViewLink', ''), 300)}"
        )

    def bin(self, *, file_id: str) -> str:
        """Move one file into the bin folder; the file is neither trashed nor deleted.

        The bin folder (``[tools.gdrive] bin_folder``, at the Drive root) is
        found by name or created: the only folder ever created. Folders are
        refused, and so are files the user does not own. All current parents
        are removed, so the file leaves its place.
        """
        if not isinstance(file_id, str) or not _GDRIVE_ID_RE.fullmatch(file_id):
            raise GoogleRefused(f"Not a valid Drive file id: {str(file_id)[:40]!r}.")
        self._write_guard()
        try:
            meta = self._file_meta(file_id)
            label = _fold(meta.get("name", ""))
            if meta.get("mimeType") == _FOLDER_MIME:
                raise GoogleRefused(
                    f"{label!r} is a folder; only single files go to the bin."
                )
            if meta.get("ownedByMe") is not True:
                # Moving it out of a shared folder would hide it from its owner.
                raise GoogleRefused(
                    f"{label!r} is owned by someone else; only your own files "
                    "go to the bin."
                )
            bin_name = self._bin_folder_name()
            found = self._folders_named(bin_name, at_root=True)
            if len(found) > 1:
                raise GoogleRefused(
                    f"{len(found)} folders named {bin_name!r} sit at the Drive "
                    "root; remove the extra ones so the bin is unique."
                )
            bin_id = (
                found[0]["id"]
                if found
                else call_with_refresh(
                    _gdrive_api_create_folder, self._credentials_path, bin_name
                )["id"]
            )
            parents = list(meta.get("parents") or [])
            if parents == [bin_id]:
                return f"{label!r} is already in {bin_name}."
            call_with_refresh(
                _gdrive_api_move,
                self._credentials_path,
                file_id,
                bin_id,
                [p for p in parents if p != bin_id],
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GoogleRefused(_RECONNECT_MSG) from exc
            raise
        return f"Moved {label!r} to {bin_name}. Nothing was deleted."

    # ------------------------------------------------------------------
    # Doc edits: add text at the end, replace one passage. Only insertText and
    # replaceAllText are ever sent; deleteContentRange never is, and Google's
    # version history keeps every edit undoable.
    # ------------------------------------------------------------------

    @staticmethod
    def _check_edit_input(file_id: Any, *texts: Any) -> None:
        """Refuse a bad id or text before any call, as ``get_document`` does."""
        if not isinstance(file_id, str) or not _GDRIVE_ID_RE.fullmatch(file_id):
            raise GoogleRefused(f"Not a valid Drive file id: {str(file_id)[:40]!r}.")
        for text in texts:
            if not isinstance(text, str):
                raise GoogleRefused("Give the text as a string.")
            if len(text) > _EDIT_MAX_TEXT:
                raise GoogleRefused(f"Text is limited to {_EDIT_MAX_TEXT} characters.")

    def _edit_target(self, file_id: str) -> Dict[str, Any]:
        self._write_guard()
        meta = self._file_meta(file_id)
        if meta.get("mimeType") != _DOC_MIME:
            raise GoogleRefused(
                f"{_fold(meta.get('name', ''))!r} is not a Google Doc, so it "
                "cannot be edited."
            )
        return meta

    @staticmethod
    def _exposure(meta: Dict[str, Any]) -> str | None:
        """Why content written to this file or folder could reach others, or None.

        Private means owned by the user and shared with no one; a missing field
        is not private.
        """
        if meta.get("ownedByMe") is not True:
            return "owned by someone else"
        if meta.get("shared") is not False:
            return "shared with others"
        return None

    def edit_target_risk(self, file_id: str) -> str | None:
        """A description of the Doc when an edit could leak, else None.

        Raises when the Doc cannot be looked up; the executor treats that as risky.
        """
        self._check_edit_input(file_id)
        self._read_guard()
        meta = self._file_meta(file_id)
        why = self._exposure(meta)
        return f"Google Doc {_fold(meta.get('name', ''))!r}, {why}" if why else None

    def save_target_risk(self, folder: str) -> str | None:
        """A description of the folder a new Doc would land in when it is exposed.

        No folder means the user's own Drive root: private. A folder that does not
        resolve to exactly one makes ``save`` refuse before any write: not a sink.
        """
        folder = " ".join(folder.split()) if isinstance(folder, str) else ""
        if not folder:
            return None
        self._read_guard()
        found = self._folders_named(folder, at_root=False)
        if len(found) != 1:
            return None
        why = self._exposure(self._file_meta(found[0]["id"]))
        return f"Drive folder {_fold(folder)!r}, {why}" if why else None

    def _batch_update(self, file_id: str, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return call_with_refresh(
                _gdocs_api_batch_update, self._credentials_path, file_id, [request]
            )
        except httpx.HTTPStatusError as exc:
            if exc.response is not None and exc.response.status_code == 403:
                raise GoogleRefused("You can view this Doc but not edit it.") from exc
            raise

    def append(self, *, file_id: str, text: str) -> str:
        """Add *text* as new paragraph(s) at the end of a Google Doc."""
        self._check_edit_input(file_id, text)
        if not text.strip():
            raise GoogleRefused("Give the text to add.")
        meta = self._edit_target(file_id)
        label = _fold(meta.get("name", ""))
        doc = call_with_refresh(
            _gdocs_api_get,
            self._credentials_path,
            file_id,
            fields="body/content/endIndex",
        )
        content = (doc.get("body") or {}).get("content") or [{}]
        # An empty Doc ends at index 2 (one empty paragraph): no break before.
        lead = "\n" if content[-1].get("endIndex", 2) > 2 else ""
        self._batch_update(
            file_id,
            {"insertText": {"text": lead + text, "endOfSegmentLocation": {}}},
        )
        return (
            f"Added {len(text)} characters to the end of {label!r}. It can be "
            "undone from the Doc's version history (File > Version history)."
        )

    def replace(self, *, file_id: str, find: str, replace: str) -> str:
        """Replace one exact passage; refused unless it occurs exactly once."""
        self._check_edit_input(file_id, find, replace)
        if not find:
            raise GoogleRefused("Give the passage to replace.")
        meta = self._edit_target(file_id)
        label = _fold(meta.get("name", ""))
        doc = call_with_refresh(
            _gdocs_api_get, self._credentials_path, file_id, includeTabsContent="true"
        )
        found = sum(seg.count(find) for seg in _doc_texts(doc))
        if found == 0:
            raise GoogleRefused(
                f"{_fold(find, 60)!r} was not found in {label!r}; nothing changed. "
                "Read the Doc and copy the passage exactly, including case."
            )
        if found > 1:
            raise GoogleRefused(
                f"{_fold(find, 60)!r} was found {found} times in {label!r}; give "
                "a longer passage that appears once. Nothing changed."
            )
        reply = self._batch_update(
            file_id,
            {
                "replaceAllText": {
                    "containsText": {"text": find, "matchCase": True},
                    "replaceText": replace,
                }
            },
        )
        changed = ((reply.get("replies") or [{}])[0].get("replaceAllText") or {}).get(
            "occurrencesChanged", 0
        )
        if changed != 1:
            raise GoogleRefused(
                f"Google changed {changed} places in {label!r}, not one; check the "
                "Doc and its version history (File > Version history)."
            )
        return (
            f"Replaced one passage in {label!r}. It can be undone from the Doc's "
            "version history (File > Version history)."
        )

    # ------------------------------------------------------------------
    # MCP tools
    # ------------------------------------------------------------------

    def mcp_tools(self) -> List[ToolSpec]:
        """Expose the MCP tool specs: three reads and four bounded writes."""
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
            ToolSpec(
                name="gdrive_save",
                description=(
                    "Save text as a NEW Google Doc in Drive. It never edits or "
                    "replaces an existing file. Optionally name an existing "
                    "folder to put it in; folders are never created."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Document name"},
                        "text": {"type": "string", "description": "Document text"},
                        "folder": {
                            "type": "string",
                            "description": "Name of an existing folder (optional)",
                            "default": "",
                        },
                    },
                    "required": ["name", "text"],
                },
                category="productivity",
            ),
            ToolSpec(
                name="gdrive_bin",
                description=(
                    "Move one Drive file into the bin folder. Nothing is ever "
                    "deleted: the file can be moved back by hand. Folders and "
                    "files owned by someone else are refused."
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
                name="gdocs_append",
                description=(
                    "Add text at the end of an existing Google Doc, as a new "
                    "paragraph. Nothing already in the Doc is changed or removed."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "file_id": {
                            "type": "string",
                            "description": "Google Drive file ID of the Doc",
                        },
                        "text": {"type": "string", "description": "Text to add"},
                    },
                    "required": ["file_id", "text"],
                },
                category="productivity",
            ),
            ToolSpec(
                name="gdocs_replace",
                description=(
                    "Replace one exact passage of an existing Google Doc. The "
                    "passage must appear exactly once, with the same letters "
                    "and case; read the Doc first and copy it."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "file_id": {
                            "type": "string",
                            "description": "Google Drive file ID of the Doc",
                        },
                        "find": {
                            "type": "string",
                            "description": "The exact passage to replace",
                        },
                        "replace": {
                            "type": "string",
                            "description": "The text to put in its place",
                        },
                    },
                    "required": ["file_id", "find", "replace"],
                },
                category="productivity",
            ),
        ]
