"""The pictures of this request's conversation, for the tools that start from one.

Set by the chat route, read by ``video_generate``. The app sends a picture as a
``data:image/...;base64,`` URL beside its message and never its file name, so a
picture is named by its place: 1 is the oldest in the conversation.
"""

from __future__ import annotations

import contextvars

PICTURES: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "conversation_pictures", default=()
)


def of_messages(messages: list) -> tuple[str, ...]:
    """Every picture of the user's messages, oldest first."""
    return tuple(
        image
        for m in messages
        if getattr(m, "role", "") == "user"
        for image in (getattr(m, "images", None) or [])
    )
