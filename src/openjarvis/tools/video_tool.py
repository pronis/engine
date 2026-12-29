"""Video generation tool: clips made on the owner's box, never a cloud."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import Any

from openjarvis.core.door import door_media_known, door_target
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.server import chat_pictures
from openjarvis.tools._stubs import BaseTool, ToolSpec

# The door's own default; sent only when the model or person asks for another.
DEFAULT_SIZE = "1280x704"
# The door holds the call while the box renders, up to 900 s, after the wait in line
# behind other people's work.
DEFAULT_TIMEOUT_S = 3600.0
# The only names the video route serves: what ``save_video`` writes.
VIDEO_NAME = re.compile(r"[0-9a-f]{32}\.mp4")

# One plain sentence per door error code, for the model and the person.
CODE_SENTENCES = {
    "unauthorized": "The door did not accept this sign-in. Sign in again.",
    "videos_not_shared": (
        "The owner has not shared video making with you on this box."
    ),
    "not_a_guest": "Video making is open to guests of the owner's box only.",
    "box_unknown": "The box that makes videos is not known to the door.",
    "invalid_api_key": "The door did not accept this sign-in. Sign in again.",
    "no_video_box": "The door has no box to make videos on right now.",
    "no_video_model": "No video model is installed on the box.",
    "too_large": "The video request was too large for the door.",
    "daily_cap": "Today's limit for this account is used up. Try again tomorrow.",
    "daily_media_cap": (
        "Today's limit of pictures and videos is used up. Try again tomorrow."
    ),
    "video_failed": (
        "The box could not make this video. Try a different prompt or picture."
    ),
    "video_lost": (
        "The box lost the video while making it, most likely a restart. Try again."
    ),
    "box_error": "The box that makes videos answered with an error. Try again later.",
    "box_unreachable": "The box that makes videos cannot be reached right now.",
    "remote_unreachable": "The owner's door cannot be reached right now.",
    "queue_timeout": (
        "The box is busy with other people's work. Try again in a few minutes."
    ),
    "box_key": "The door cannot sign in to the box that makes videos.",
    "box_locked": (
        "The box is locked; it unlocks itself within a minute, try again shortly."
    ),
    "invalid_request": "The door refused this video request.",
    "video_timeout": "The video took too long to make and was stopped.",
    "box_load_timeout": (
        "The box was still loading the video model. Try again in a few minutes."
    ),
}
# The door words these for people and names the exact limit or the box's reason.
# video_failed is not among them: its message is the box's raw upstream error.
RELAYED_CODES = ("invalid_request", "too_large")
RELAYED_MAX_CHARS = 300
_TAG_OR_CONTROL = re.compile(r"<[^>]*>?|[\x00-\x1f\x7f-\x9f]")
CODE_PATTERN = re.compile(r"[a-z0-9_]{1,40}")

# What the door takes as a start or end picture.
PICTURE_DATA_URI = re.compile(r"data:image/(png|jpeg|webp);base64,", re.IGNORECASE)
_NUMBER = re.compile(r"(?:picture|image|photo)?\s*#?\s*(\d+)", re.IGNORECASE)


def _picture(reference: Any, pictures: tuple[str, ...]) -> str:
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
            f" {_listing(count)}."
        )
    picture = pictures[index]
    if not picture.startswith("data:"):
        picture = f"data:image/jpeg;base64,{picture}"
    if not PICTURE_DATA_URI.match(picture):
        raise ValueError(
            f"Picture {index + 1} is not a PNG, JPEG or WebP picture, which a video"
            " can start from."
        )
    return picture


def _size_of(body: dict[str, Any]) -> dict[str, str]:
    # With a picture and no size the door picks the canvas: unknown here.
    if "size" in body:
        return {"size": body["size"]}
    return {} if "image" in body else {"size": DEFAULT_SIZE}


def _listing(count: int) -> str:
    return ", ".join(f"picture {i}" for i in range(1, count + 1)) + (
        ", or 'latest'" if count > 1 else ""
    ) + " (1 is the oldest)"


def _door_timeout() -> float:
    try:
        return float(
            os.environ.get("OPENJARVIS_VIDEO_TIMEOUT_S") or DEFAULT_TIMEOUT_S
        )
    except ValueError:
        return DEFAULT_TIMEOUT_S


def _limits() -> tuple[str, str]:
    """What the box's video model can do, as the door last said it: a sentence for the
    description, and the seconds parameter's bound."""
    video = (door_media_known() or {}).get("video") or {}
    limits = video.get("limits")
    if not limits:  # not said yet: promise nothing, the door refuses in words
        return (
            "What sizes, lengths and pictures the box takes depends on its video model:"
            " use the defaults, and a refusal names the limit.",
            "Length in seconds. Leave it out for the default of 5.",
        )
    inputs = video.get("inputs") or {}
    facts = []
    if sizes := limits.get("sizes"):
        facts.append(f"it makes these sizes only: {', '.join(sizes)}")
    if "seconds" in limits:
        facts.append(f"a video lasts at most {limits['seconds']:g} seconds")
    if limits.get("audio") is False:
        facts.append("videos have no sound")
    if not inputs.get("first_frame"):
        facts.append("it cannot start from a picture")
    if not inputs.get("last_frame"):
        facts.append("it cannot end on a given picture")
    most = f" At most {limits['seconds']:g}." if "seconds" in limits else ""
    return (
        f"On this box: {'; '.join(facts)}. When the user asks for something it cannot"
        " do, say so.",
        f"Length in seconds, above 0.{most} Default 5.",
    )


def videos_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "videos"


def save_video(mp4: bytes) -> str:
    """Write ``mp4`` into the engine's own videos folder and return its file name."""
    folder = videos_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.mp4"
    (folder / name).write_bytes(mp4)
    return name


def _is_mp4(data: bytes) -> bool:
    return len(data) > 12 and data[4:8] == b"ftyp"


def _door_error(resp: Any) -> str:
    try:
        error = resp.json()["error"]
        code, message = str(error.get("code", "")), str(error.get("message", ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        # A proxy's HTML 502/504: the door itself never answered.
        return "The connection to the door dropped before it answered. Try again."
    if code in RELAYED_CODES:
        # A friend reads this: no markup, no control characters, a bounded length.
        shown = _TAG_OR_CONTROL.sub(" ", message)
        shown = " ".join(shown.split())[:RELAYED_MAX_CHARS]
        if shown:
            return shown
    if code in CODE_SENTENCES:
        return CODE_SENTENCES[code]
    # Never the raw upstream text: a friend reads this.
    shown = code if CODE_PATTERN.fullmatch(code) else "unknown"
    return f"The door refused this video request (code {shown})."


@ToolRegistry.register("video_generate")
class VideoGenerateTool(BaseTool):
    """Generate a short video on the owner's box.

    ``[speech] api_base`` set: through that guest door, no credential.
    Empty: through the local proxy at ``[engine.llamacpp] host``, with the
    ``LLAMACPP_API_KEY`` bearer.
    """

    tool_id = "video_generate"
    group = "Documents and pictures"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        facts, seconds = _limits()
        pictures = {
            "image": {
                "type": "string",
                "description": (
                    "The picture the video starts from (its first frame): a number"
                    " for its place among the pictures in the conversation, 1 being"
                    " the oldest, or 'latest'. Leave it out when the conversation"
                    " has one picture and the video should start from it, or none."
                ),
            },
            "last_frame": {
                "type": "string",
                "description": (
                    "A picture the video ends on, named like `image`. Only when the"
                    " user wants a given ending. The box may refuse it: not every video"
                    " model takes one."
                ),
            },
        }
        return ToolSpec(
            name="video_generate",
            description=(
                "Generate a short video from a text description. The video is shown to"
                " the user in the chat; you get no video back. It takes minutes and"
                " holds up everyone else on the box, so use the defaults unless the"
                " user asks for another size or length. One video per call. The prompt"
                " is at most 2000 characters: write a short visual description of the"
                " scene and its movement (subject, setting, camera, style), never a"
                " long text. The video can start from one picture the user gave (its"
                " first frame), in this message or an earlier one: name it in"
                " `image`, or leave `image` out when the conversation has exactly"
                " one picture and the video should start from it. With several"
                " pictures, pick the one to start from and describe what the"
                " others show in the prompt. A refusal names the limit it hit: fix"
                " that and call again once. " + facts
            ),
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": (
                            "Short visual description of the video, at most 2000"
                            " characters."
                        ),
                    },
                    "size": {
                        "type": "string",
                        "description": (
                            "WIDTHxHEIGHT, one the box makes. Leave it out for the"
                            " default, '1280x704'."
                        ),
                    },
                    "seconds": {
                        "type": "number",
                        "description": seconds,
                    },
                    **pictures,
                },
                "required": ["prompt"],
            },
            category="media",
            # Past the HTTP timeout, so the door's answer is what ends the call.
            timeout_seconds=_door_timeout() + 30,
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        def fail(message: str) -> ToolResult:
            return ToolResult(
                tool_name="video_generate", content=message, success=False
            )

        prompt = params.get("prompt", "")
        if not prompt:
            return fail("No prompt provided.")
        body: dict[str, Any] = {"prompt": prompt}
        for key in ("size", "seconds", "seed"):
            if params.get(key) is not None:
                body[key] = params[key]

        try:
            self._add_pictures(body, params)
        except ValueError as exc:
            return fail(str(exc))

        target = door_target()
        if target is None:
            return fail(
                "Video generation is not set up: no door address in [speech]"
                " api_base and no proxy in [engine.llamacpp] host."
            )
        base, headers, _ = target

        import httpx

        try:
            resp = httpx.post(
                f"{base}/videos/generations",
                json=body,
                headers=headers,
                timeout=_door_timeout(),
            )
        except httpx.TimeoutException:
            return fail(CODE_SENTENCES["video_timeout"])
        except httpx.HTTPError as exc:
            return fail(f"Video generation error: {type(exc).__name__}")
        if resp.status_code != 200:
            return fail(_door_error(resp))
        if not _is_mp4(resp.content):
            return fail("Video generation error: the door's answer was not a video.")

        name = save_video(resp.content)
        return ToolResult(
            tool_name="video_generate",
            content="The video is generated and shown to the user.",
            success=True,
            metadata={"video": name, **_size_of(body)},
        )

    @staticmethod
    def _add_pictures(body: dict[str, Any], params: dict[str, Any]) -> None:
        """Put the start (and end) picture the model named into *body*."""
        pictures = chat_pictures.PICTURES.get()
        first, last = params.get("image"), params.get("last_frame")
        first = None if first == "" else first
        last = None if last == "" else last
        if first is None and len(pictures) == 1 and last is None:
            first = "1"  # the person attached one picture: they meant it
        elif first is None and pictures and (last is not None or len(pictures) > 1):
            raise ValueError(
                "Name the picture to start from in `image`:"
                f" {_listing(len(pictures))}."
            )
        if first is not None:
            body["image"] = _picture(first, pictures)
        if last is not None:
            body["last_frame"] = _picture(last, pictures)


__all__ = [
    "CODE_SENTENCES",
    "VIDEO_NAME",
    "VideoGenerateTool",
    "save_video",
    "videos_dir",
]
