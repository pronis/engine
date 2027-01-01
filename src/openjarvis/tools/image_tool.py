"""Image generation tool: pictures made on the owner's box, never a cloud."""

from __future__ import annotations

import base64
import binascii
import re
import uuid
from pathlib import Path
from typing import Any

from openjarvis.core.door import door_target
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

# 1024x1024 takes ~50 s and holds up everyone else on the box: 512 is the default.
DEFAULT_SIZE = "512x512"
# A door answers 512x512 in ~10-20 s; the rest is the wait in line behind other
# people's work, and one video there takes up to 15 minutes.
_TIMEOUT_S = 3600.0
# The only names the image route serves: what ``save_image`` writes.
IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.png")


def images_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "images"


def save_image(png: bytes) -> str:
    """Write ``png`` into the engine's own images folder and return its file name."""
    folder = images_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.png"
    (folder / name).write_bytes(png)
    return name


def _door_message(resp: Any) -> str:
    try:
        return str(resp.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {resp.status_code}"


@ToolRegistry.register("image_generate")
class ImageGenerateTool(BaseTool):
    """Generate an image on the owner's box.

    ``[speech] api_base`` set: through that guest door, no credential.
    Empty: through the local proxy at ``[engine.llamacpp] host``, with the
    ``LLAMACPP_API_KEY`` bearer.
    """

    tool_id = "image_generate"
    group = "Documents and pictures"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="image_generate",
            description=(
                "Generate an image from a text description. The picture is shown to the"
                " user in the chat; you get no image back. It never receives the"
                " pictures in the conversation: to draw something based on one, look at"
                " it yourself and describe what it shows in the prompt. It takes 10 to"
                " 20 seconds at the default size, so use that unless the user asks for"
                " another."
                " One picture per call. The prompt is at most 2000 characters: when"
                " asked for a picture of a conversation or a long text, write a short"
                " visual description of what to draw (subject, setting, style), never"
                " the text itself. A refusal names the limit it hit: fix that and call"
                " again once."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": (
                            "Short visual description of the image, at most 2000"
                            " characters."
                        ),
                    },
                    "size": {
                        "type": "string",
                        "description": (
                            "WIDTHxHEIGHT, both multiples of 16, at most 1536x1536 in"
                            " area. Default '512x512'. Larger"
                            " sizes take minutes and block everyone else on the box."
                        ),
                    },
                },
                "required": ["prompt"],
            },
            category="media",
            # Past the HTTP timeout, so the door's answer is what ends the call.
            timeout_seconds=_TIMEOUT_S + 30,
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        def fail(message: str) -> ToolResult:
            return ToolResult(
                tool_name="image_generate", content=message, success=False
            )

        prompt = params.get("prompt", "")
        if not prompt:
            return fail("No prompt provided.")
        size = params.get("size") or DEFAULT_SIZE

        target = door_target()
        if target is None:
            return fail(
                "Image generation is not set up: no door address in [speech]"
                " api_base and no proxy in [engine.llamacpp] host."
            )
        base, headers, _ = target

        import httpx

        try:
            resp = httpx.post(
                f"{base}/images/generations",
                json={
                    "prompt": prompt,
                    "size": size,
                    "n": 1,
                    "response_format": "b64_json",
                },
                headers=headers,
                timeout=_TIMEOUT_S,
            )
        except httpx.HTTPError as exc:
            return fail(f"Image generation error: {type(exc).__name__}")
        if resp.status_code != 200:
            return fail(_door_message(resp))
        try:
            png = base64.b64decode(resp.json()["data"][0]["b64_json"], validate=True)
        except (ValueError, KeyError, IndexError, TypeError, binascii.Error):
            return fail("Image generation error: the door's answer held no image.")

        name = save_image(png)
        return ToolResult(
            tool_name="image_generate",
            content="The image is generated and shown to the user.",
            success=True,
            metadata={"image": name, "size": size},
        )


__all__ = ["IMAGE_NAME", "ImageGenerateTool", "images_dir", "save_image"]
