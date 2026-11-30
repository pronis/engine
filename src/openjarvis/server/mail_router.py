"""``GET /v1/mail/recent``: the newest messages of every connected IMAP account.

A reader that shows the owner their inbox (a dashboard's morning mail panel)
asks here instead of keeping credentials of its own: the accounts are the ones
connected through ``/v1/connectors/{gmail_imap,imap}/connect``, read through the
same connector ``sync`` that fills the knowledge store.

Every authenticated principal reaches ``/v1/*``, and a coding agent's child
holds one of those tokens, so the owner's mail answers only a principal named
in ``security.mail_read_principals``. Nobody is the default.

Each message carries its plain-text body, cut at ``BODY_CHARS``, so the panel
can open one without a second login: ``sync`` already fetched it. With it come
``uid`` and ``uidvalidity``, which ``POST /v1/mail/seen`` takes back to mark that
message read on the server once the owner has opened it.
``flagged`` is the message's star (IMAP ``\\Flagged``), which the page ranks first.

``unseen=true`` answers with the newest unread messages only (IMAP ``SEARCH
UNSEEN``), for a reader triaging what is left to read: its *limit* may reach
``UNSEEN_LIMIT``, since a deep pass over the unread is what it is for.
"""

from __future__ import annotations

import imaplib
import logging
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from openjarvis.core.registry import ConnectorRegistry

logger = logging.getLogger(__name__)

#: Connectors whose accounts are mailboxes read over IMAP.
MAIL_CONNECTORS = ("gmail_imap", "imap")
#: Body characters kept per message: enough to read a letter, not a newsletter archive.
BODY_CHARS = 20000
#: Messages per account a plain read may ask for, and an unread-only one.
LIMIT = 50
UNSEEN_LIMIT = 2000

router = APIRouter(prefix="/v1/mail", tags=["mail"])


def _require_reader(request: Request) -> None:
    config = getattr(request.app.state, "config", None)
    security = getattr(config, "security", None)
    readers = getattr(security, "mail_read_principals", None) or []
    caller = getattr(request.state, "principal", None)
    if not caller or caller not in readers:
        raise HTTPException(
            status_code=403,
            detail=f"principal {caller!r} may not read the mail; "
            "[security] mail_read_principals names who may",
        )


def _connector_accounts(
    connector_id: str, limit: int, unseen: bool = False
) -> List[Dict[str, Any]]:
    """One entry per account of *connector_id*, newest message first."""
    import openjarvis.connectors  # noqa: F401  (registers the connectors)

    if not ConnectorRegistry.contains(connector_id):
        return []
    connector = ConnectorRegistry.get(connector_id)(
        max_messages=limit, unseen_only=unseen
    )
    if not connector.is_connected():
        return []
    by_account: Dict[str, List[Dict[str, Any]]] = {}
    for doc in connector.sync():
        account = str(doc.metadata.get("account", ""))
        by_account.setdefault(account, []).append(
            {
                "id": doc.doc_id,
                "headers": dict(doc.metadata.get("headers") or {}),
                "read": doc.metadata.get("seen") is True,
                "flagged": doc.metadata.get("flagged") is True,
                "body": (doc.content or "")[:BODY_CHARS],
                "uid": str(doc.metadata.get("imap_uid", "")),
                "uidvalidity": str(doc.metadata.get("imap_uidvalidity", "")),
            }
        )
    reached = getattr(connector, "reached", {})
    return [
        {
            "connector": connector_id,
            "account": address,
            "reached": ok,
            "messages": by_account.get(address, []),
        }
        for address, ok in reached.items()
    ]


@router.get("/recent")
async def recent_mail(
    request: Request,
    limit: int = Query(12, ge=1, le=UNSEEN_LIMIT),
    unseen: bool = False,
) -> Dict[str, Any]:
    """The newest *limit* messages per connected account: headers and body."""
    _require_reader(request)
    if not unseen and limit > LIMIT:
        raise HTTPException(
            status_code=422, detail=f"limit is at most {LIMIT} unless unseen"
        )
    accounts: List[Dict[str, Any]] = []
    for connector_id in MAIL_CONNECTORS:
        try:
            accounts += await run_in_threadpool(
                _connector_accounts, connector_id, limit, unseen
            )
        except (OSError, ValueError) as exc:
            # One connector's broken file or network must not hide the others.
            logger.warning("mail: %s could not be read: %s", connector_id, exc)
    return {"accounts": accounts}


class SeenRequest(BaseModel):
    connector: str
    account: str
    uid: str
    uidvalidity: str


@router.post("/seen")
async def mark_seen(request: Request, body: SeenRequest) -> Dict[str, Any]:
    """Mark one message read on its server, as ``/recent`` named it.

    The same principals as the read: the flag changes nothing but what the
    owner's own clients show as unread.
    """
    _require_reader(request)
    import openjarvis.connectors  # noqa: F401  (registers the connectors)

    if body.connector not in MAIL_CONNECTORS or not ConnectorRegistry.contains(
        body.connector
    ):
        raise HTTPException(404, detail=f"no mail connector {body.connector!r}")
    connector = ConnectorRegistry.get(body.connector)()
    try:
        seen = await run_in_threadpool(
            connector.mark_seen, body.account, body.uid, body.uidvalidity
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, imaplib.IMAP4.error) as exc:
        raise HTTPException(status_code=502, detail=f"the mail server: {exc}") from exc
    if not seen:
        raise HTTPException(
            status_code=409, detail="that message is no longer where it was read"
        )
    return {"seen": True}
