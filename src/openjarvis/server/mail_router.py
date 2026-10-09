"""``GET /v1/mail/recent``: the newest messages of every connected IMAP account.

A reader that shows the owner their inbox (a dashboard's morning mail panel)
asks here instead of keeping credentials of its own: the accounts are the ones
connected through ``/v1/connectors/{gmail_imap,imap}/connect``, read through the
same connector ``sync`` that fills the knowledge store.

Every authenticated principal reaches ``/v1/*``, and a coding agent's child
holds one of those tokens, so the owner's mail answers only a principal named
in ``security.mail_read_principals``. Nobody is the default.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from openjarvis.core.registry import ConnectorRegistry

logger = logging.getLogger(__name__)

#: Connectors whose accounts are mailboxes read over IMAP.
MAIL_CONNECTORS = ("gmail_imap", "imap")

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


def _connector_accounts(connector_id: str, limit: int) -> List[Dict[str, Any]]:
    """One entry per account of *connector_id*, newest message first."""
    import openjarvis.connectors  # noqa: F401  (registers the connectors)

    if not ConnectorRegistry.contains(connector_id):
        return []
    connector = ConnectorRegistry.get(connector_id)(max_messages=limit)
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
    request: Request, limit: int = Query(12, ge=1, le=50)
) -> Dict[str, Any]:
    """The newest *limit* messages' headers per connected account; no bodies."""
    _require_reader(request)
    accounts: List[Dict[str, Any]] = []
    for connector_id in MAIL_CONNECTORS:
        try:
            accounts += await run_in_threadpool(
                _connector_accounts, connector_id, limit
            )
        except (OSError, ValueError) as exc:
            # One connector's broken file or network must not hide the others.
            logger.warning("mail: %s could not be read: %s", connector_id, exc)
    return {"accounts": accounts}
