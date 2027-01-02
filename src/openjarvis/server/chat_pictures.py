"""The pictures of this request's conversation, for the tools that start from one.

Set by the chat route, read by ``image_generate`` and ``video_generate``. The app
sends a picture as a ``data:image/...;base64,`` URL beside its message and never its
file name, so a picture is named by its place: 1 is the oldest in the conversation.
"""

from __future__ import annotations

import contextvars
import re
from typing import Any

PICTURES: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "conversation_pictures", default=()
)
# How many of them, the newest, came with the message being answered.
ATTACHED: contextvars.ContextVar[int] = contextvars.ContextVar(
    "attached_pictures", default=0
)

# What the door takes as a picture to start from.
PICTURE_DATA_URI = re.compile(r"data:image/(png|jpeg|webp);base64,", re.IGNORECASE)
_NUMBER = re.compile(r"(?:picture|image|photo)?\s*#?\s*(\d+)", re.IGNORECASE)


def begin(messages: list) -> None:
    """Set this request's pictures from its messages, the last one being answered."""
    PICTURES.set(of_messages(messages))
    ATTACHED.set(len(of_messages(messages[-1:])))


def of_messages(messages: list) -> tuple[str, ...]:
    """Every picture of the user's messages, oldest first."""
    return tuple(
        image
        for m in messages
        if getattr(m, "role", "") == "user"
        for image in (getattr(m, "images", None) or [])
    )


def named(reference: Any, pictures: tuple[str, ...]) -> str:
    """The data URI *reference* names among the conversation's *pictures*.

    Raises ValueError with the sentence the model reads. The app sends a picture
    without its file name, so it is named by its place: ``1`` is the oldest.
    """
    count = len(pictures)
    ref = str(reference).strip().lower()
    if not count:
        raise ValueError("There is no picture in this conversation to start from.")
    if ref in ("latest", "last", "newest"):
        index = count - 1
    elif (m := _NUMBER.fullmatch(ref)) and 1 <= int(m.group(1)) <= count:
        index = int(m.group(1)) - 1
    else:
        raise ValueError(
            f"No picture is named {reference!r}. Pictures in this conversation:"
            f" {listing(count)}."
        )
    picture = pictures[index]
    if not picture.startswith("data:"):
        picture = f"data:image/jpeg;base64,{picture}"
    if not PICTURE_DATA_URI.match(picture):
        raise ValueError(
            f"Picture {index + 1} is not a PNG, JPEG or WebP picture, the kinds the box"
            " can start from."
        )
    return picture


def listing(count: int) -> str:
    return ", ".join(f"picture {i}" for i in range(1, count + 1)) + (
        ", or 'latest'" if count > 1 else ""
    ) + " (1 is the oldest)"
