"""A fake Google (Drive v3, Docs v1, Calendar v3, People v1) behind ``httpx``.

``FakeGoogle`` records every request of every method and answers like the real
endpoints the Drive, Calendar and Contacts tools use. Anything the tools should
never call (DELETE, a ``/trash`` path) is recorded and answered like a success,
so a test that asserts on ``calls`` sees it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
import pytest

FOLDER = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"
ALL_SCOPES = (
    "openid https://www.googleapis.com/auth/drive "
    "https://www.googleapis.com/auth/calendar "
    "https://www.googleapis.com/auth/contacts.readonly"
)


class FakeGoogle:
    def __init__(self) -> None:
        self.calls: List[Tuple[str, str, Dict[str, Any], Any]] = []
        self.files: Dict[str, Dict[str, Any]] = {}
        self.texts: Dict[str, str] = {}
        self.events: List[Dict[str, Any]] = []
        self.people: List[Dict[str, Any]] = []
        self.people_page_size = 2
        self.fail_status: Optional[int] = None
        # Docs batchUpdate only (a view-only Doc reads fine and refuses the write).
        self.fail_docs_write: Optional[int] = None
        # Docs v1 documents.get answers (a fid -> JSON), for tabs and headers.
        self.doc_override: Dict[str, Dict[str, Any]] = {}
        self._n = 0

    # -- seeding ---------------------------------------------------------
    def add_file(
        self,
        name: str,
        mime: str = DOC,
        parents=("root",),
        text="",
        owned=True,
        shared=False,
    ) -> str:
        self._n += 1
        fid = f"file{self._n:012d}"
        self.files[fid] = {
            "id": fid,
            "name": name,
            "mimeType": mime,
            "parents": list(parents),
            "ownedByMe": owned,
            "shared": shared,
            "modifiedTime": "2026-10-30T10:00:00Z",
            "webViewLink": f"https://docs.example/{fid}",
        }
        self.texts[fid] = text
        return fid

    # -- plumbing ----------------------------------------------------------
    def _resp(self, method: str, url: str, body: Any = None, text: str | None = None):
        status = self.fail_status or 200
        req = httpx.Request(method, url)
        if text is not None:
            return httpx.Response(status, text=text, request=req)
        return httpx.Response(status, json=body, request=req)

    def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        params = {k: str(v) for k, v in (kw.get("params") or {}).items()}
        payload = kw.get("json") if "json" in kw else kw.get("content")
        self.calls.append((method, url, params, payload))
        path = urlparse(url).path
        if self.fail_status:
            return self._resp_status(method, url, self.fail_status)
        if method == "GET":
            return self._get(url, path, params)
        if method == "POST":
            return self._post(url, path, params, kw)
        if method == "PATCH":
            return self._patch(url, path, params)
        return self._resp(method, url, {})  # DELETE, PUT ...: never expected

    # -- Drive -------------------------------------------------------------
    def _find(self, q: str) -> List[Dict[str, Any]]:
        out = list(self.files.values())
        if m := re.search(r"name = '((?:[^'\\]|\\.)*)'", q):
            want = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
            out = [f for f in out if f["name"] == want]
        if f"mimeType = '{FOLDER}'" in q:
            out = [f for f in out if f["mimeType"] == FOLDER]
        elif m := re.search(r"mimeType = '([^']*)'", q):
            out = [f for f in out if f["mimeType"] == m.group(1)]
        if "'root' in parents" in q:
            out = [f for f in out if "root" in f["parents"]]
        return out

    def _doc_json(self, fid: str, params: Dict[str, str]) -> Dict[str, Any]:
        if fid in self.doc_override:
            return self.doc_override[fid]
        content, start = [], 1
        for line in (self.texts[fid] + "\n").splitlines(keepends=True):
            end = start + len(line)
            content.append(
                {
                    "startIndex": start,
                    "endIndex": end,
                    "paragraph": {"elements": [{"textRun": {"content": line}}]},
                }
            )
            start = end
        body = {"content": content}
        if params.get("includeTabsContent") == "true":
            return {"tabs": [{"documentTab": {"body": body}}]}
        return {"body": body}

    def _get(self, url: str, path: str, params: Dict[str, str]):
        if m := re.search(r"/v1/documents/([^/:]+)$", path):
            if m.group(1) not in self.files:
                return self._resp_status("GET", url, 404)
            return self._resp("GET", url, self._doc_json(m.group(1), params))
        if path.endswith("/drive/v3/files"):
            return self._resp("GET", url, {"files": self._find(params.get("q", ""))})
        if m := re.search(r"/drive/v3/files/([^/]+)/export$", path):
            return self._resp("GET", url, text=self.texts[m.group(1)])
        if m := re.search(r"/drive/v3/files/([^/]+)$", path):
            if m.group(1) not in self.files:
                return self._resp_status("GET", url, 404)
            return self._resp("GET", url, self.files[m.group(1)])
        if "/calendar/v3/calendars/" in path and path.endswith("/events"):
            return self._resp("GET", url, {"items": self.events})
        if path.endswith("/people/me/connections"):
            start = int(params.get("pageToken") or 0)
            page = self.people[start : start + self.people_page_size]
            body: Dict[str, Any] = {"connections": page}
            if start + self.people_page_size < len(self.people):
                body["nextPageToken"] = str(start + self.people_page_size)
            return self._resp("GET", url, body)
        raise AssertionError(f"unexpected GET {url}")

    def _resp_status(self, method: str, url: str, status: int):
        return httpx.Response(status, json={}, request=httpx.Request(method, url))

    def _batch_update(self, url: str, fid: str, requests: List[Dict[str, Any]]):
        if self.fail_docs_write:
            return self._resp_status("POST", url, self.fail_docs_write)
        replies: List[Dict[str, Any]] = []
        for req in requests:
            if "insertText" in req:
                assert req["insertText"]["endOfSegmentLocation"] == {}
                self.texts[fid] += req["insertText"]["text"]
                replies.append({})
            elif "replaceAllText" in req:
                crit = req["replaceAllText"]["containsText"]
                assert crit["matchCase"] is True
                n = self.texts[fid].count(crit["text"])
                self.texts[fid] = self.texts[fid].replace(
                    crit["text"], req["replaceAllText"]["replaceText"]
                )
                replies.append({"replaceAllText": {"occurrencesChanged": n}})
            else:
                raise AssertionError(f"unexpected Docs request {sorted(req)}")
        return self._resp("POST", url, {"documentId": fid, "replies": replies})

    def _post(self, url: str, path: str, params: Dict[str, str], kw: Dict[str, Any]):
        if m := re.search(r"/v1/documents/([^/:]+):batchUpdate$", path):
            return self._batch_update(url, m.group(1), kw["json"]["requests"])
        if path.endswith("/upload/drive/v3/files"):
            raw = kw["content"].decode()
            parts = re.split(r"--[0-9a-f]{32}(?:--)?\r\n?", raw)
            meta_part, media_part = [p for p in parts if p.strip()][:2]
            meta = json.loads(meta_part.split("\r\n\r\n", 1)[1])
            text = media_part.split("\r\n\r\n", 1)[1].rstrip("\r\n")
            fid = self.add_file(
                meta["name"], meta["mimeType"], meta.get("parents", ["root"]), text
            )
            return self._resp("POST", url, self.files[fid])
        if path.endswith("/drive/v3/files"):
            body = kw["json"]
            fid = self.add_file(
                body["name"], body["mimeType"], body.get("parents", ["root"])
            )
            return self._resp("POST", url, self.files[fid])
        if path.endswith("/calendar/v3/calendars/primary/events"):
            event = {**kw["json"], "id": "evt1", "htmlLink": "https://cal.example/evt1"}
            self.events.append(event)
            return self._resp("POST", url, event)
        raise AssertionError(f"unexpected POST {url}")

    def _patch(self, url: str, path: str, params: Dict[str, str]):
        m = re.search(r"/drive/v3/files/([^/]+)$", path)
        assert m, f"unexpected PATCH {url}"
        f = self.files[m.group(1)]
        gone = set(filter(None, params.get("removeParents", "").split(",")))
        f["parents"] = [p for p in f["parents"] if p not in gone]
        f["parents"] += [p for p in params.get("addParents", "").split(",") if p]
        return self._resp("PATCH", url, f)


@pytest.fixture()
def google(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A connected Google (every scope) with the fake behind ``httpx``."""
    from openjarvis.connectors import oauth

    fake = FakeGoogle()
    creds = tmp_path / "google.json"
    creds.write_text(json.dumps({"access_token": "t", "scope": ALL_SCOPES}))
    monkeypatch.setattr(oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(creds))
    for method in ("get", "post", "patch", "delete", "put"):
        monkeypatch.setattr(
            httpx,
            method,
            lambda url, _m=method.upper(), **kw: fake.request(_m, url, **kw),
        )
    monkeypatch.setattr(
        httpx,
        "request",
        lambda method, url, **kw: fake.request(method.upper(), url, **kw),
    )
    fake.creds = creds  # type: ignore[attr-defined]
    return fake


def set_scope(fake: FakeGoogle, scope: str) -> None:
    creds: Path = fake.creds  # type: ignore[attr-defined]
    creds.write_text(json.dumps({"access_token": "t", "scope": scope}))
