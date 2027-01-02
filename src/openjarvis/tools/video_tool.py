"""Video generation tool: clips made on the owner's box, never a cloud."""

from __future__ import annotations

import base64
import os
import re
import uuid
from pathlib import Path
from typing import Any

from openjarvis.core.door import door_media, door_media_known, door_target
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.server import chat_pictures
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.image_tool import png_of, takes_pictures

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
    "no_image_box": "The door has no box to draw the video's first frame on.",
    "no_edit_model": "No model that draws from pictures is installed on the box.",
    "pictures_not_shared": (
        "The owner has not shared drawing from pictures with you on this box."
    ),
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
# The image route's own limit on a prompt.
FRAME_PROMPT_MAX_CHARS = 2000
FRAME_PROMPT = (
    "One still picture, the opening frame of a film, made from the given pictures:"
    " keep their subject and their style. The film: "
)
_TAG_OR_CONTROL = re.compile(r"<[^>]*>?|[\x00-\x1f\x7f-\x9f]")
CODE_PATTERN = re.compile(r"[a-z0-9_]{1,40}")


def _frame_size(size: str | None) -> str:
    """The size to draw a first frame at: the video's, in the image model's 32s."""
    if not size:
        known = ((door_media_known() or {}).get("video") or {}).get("limits") or {}
        sizes = known.get("sizes") or [DEFAULT_SIZE]
        size = DEFAULT_SIZE if DEFAULT_SIZE in sizes else sizes[0]
    sides = re.fullmatch(r"(\d{2,5})x(\d{2,5})", size)
    if sides is None:
        return DEFAULT_SIZE  # the video request itself is refused in words
    return "x".join(str(max(int(side) // 32, 2) * 32) for side in sides.groups())


def _size_of(body: dict[str, Any]) -> dict[str, str]:
    # With a picture and no size the door picks the canvas: unknown here.
    if "size" in body:
        return {"size": body["size"]}
    return {} if "image" in body else {"size": DEFAULT_SIZE}


def _door_timeout() -> float:
    try:
        return float(
            os.environ.get("OPENJARVIS_VIDEO_TIMEOUT_S") or DEFAULT_TIMEOUT_S
        )
    except ValueError:
        return DEFAULT_TIMEOUT_S


_REFERENCES = (
    " When the pictures are an inspiration (a style, a character, a place) and not the"
    " scene itself, name them in `references` instead of `image`: a first frame is"
    " drawn from them, then filmed. It takes several minutes more. Several pictures"
    " in the user's message are used that way when you name none."
)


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
        draws = takes_pictures(door_media_known())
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
        if draws:
            pictures["references"] = {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Pictures to take the look or the subject from, named like `image`:"
                    " a first frame is drawn from them, then filmed. Never together"
                    " with `image`."
                ),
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
                " others show in the prompt."
                + (_REFERENCES if draws else "")
                + " A refusal names the limit it hit: fix"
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
            # Twice: a first frame drawn from pictures is a call of its own.
            timeout_seconds=2 * _door_timeout() + 30,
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
            references = self._references(params)
            if not references:
                self._add_pictures(body, params)
            elif params.get("last_frame") not in (None, ""):
                body["last_frame"] = chat_pictures.named(
                    params["last_frame"], chat_pictures.PICTURES.get()
                )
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
            if references:
                drawn = httpx.post(
                    f"{base}/images/generations",
                    json={
                        "prompt": (FRAME_PROMPT + prompt)[:FRAME_PROMPT_MAX_CHARS],
                        "n": 1,
                        "response_format": "b64_json",
                        "size": _frame_size(body.get("size")),
                        "images": references,
                    },
                    headers=headers,
                    timeout=_door_timeout(),
                )
                if drawn.status_code != 200:
                    return fail(_door_error(drawn))
                if (png := png_of(drawn)) is None:
                    return fail("Video generation error: no first frame was drawn.")
                encoded = base64.b64encode(png).decode()
                body["image"] = f"data:image/png;base64,{encoded}"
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
    def _references(params: dict[str, Any]) -> list[str]:
        """The pictures to draw a first frame from: those named, else, with no frame
        named, the several that came with the message. Empty: none is drawn."""
        pictures, wanted = chat_pictures.PICTURES.get(), params.get("references")
        frames = [params.get(key) for key in ("image", "last_frame")]
        if not wanted:
            attached = chat_pictures.ATTACHED.get()
            if any(f not in (None, "") for f in frames) or attached < 2:
                return []
            if not takes_pictures(door_media()):
                return []
            first = len(pictures) - attached
            wanted = range(first + 1, len(pictures) + 1)
        elif frames[0] not in (None, ""):
            raise ValueError(
                "Give `image` to film a picture as it is, or `references` to draw a"
                " first frame from pictures, not both."
            )
        elif not takes_pictures(door_media()):
            raise ValueError(
                "The box cannot draw a first frame from pictures: start from one in"
                " `image`, or describe them in the prompt, without `references`."
            )
        elif not isinstance(wanted, list):
            wanted = [wanted]
        return [chat_pictures.named(ref, pictures) for ref in wanted]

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
                f" {chat_pictures.listing(len(pictures))}."
            )
        if first is not None:
            body["image"] = chat_pictures.named(first, pictures)
        if last is not None:
            body["last_frame"] = chat_pictures.named(last, pictures)


__all__ = [
    "CODE_SENTENCES",
    "VIDEO_NAME",
    "VideoGenerateTool",
    "save_video",
    "videos_dir",
]
