"""OpenAI Whisper API speech-to-text backend (cloud)."""

from __future__ import annotations

import io
import os
from typing import List, Optional

from openjarvis.core.door import door_token
from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import SpeechBackend, TranscriptionResult

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None  # type: ignore[assignment, misc]


@SpeechRegistry.register("openai")
class OpenAIWhisperBackend(SpeechBackend):
    """Cloud speech-to-text using OpenAI Whisper API."""

    backend_id = "openai"
    supports_hotwords = True

    def __init__(self, api_key: Optional[str] = None, base_url: str = "") -> None:
        # A friend's door reached through its website takes the device token as the key,
        # before any OpenAI key, which would otherwise leak to the friend's box.
        self._api_key = (
            door_token(base_url) or api_key or os.environ.get("OPENAI_API_KEY", "")
        )
        self._base_url = base_url
        self._client: Optional[OpenAI] = None
        if self._base_url and OpenAI is not None:
            # A lent server authenticates by network identity; the SDK still
            # insists on some key.
            self._client = OpenAI(
                api_key=self._api_key or "unused", base_url=self._base_url
            )
        elif self._api_key and OpenAI is not None:
            self._client = OpenAI(api_key=self._api_key)

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio using OpenAI's Whisper API."""
        if self._client is None:
            raise RuntimeError("OpenAI client not initialized (missing API key?)")

        ext = format if not format.startswith(".") else format[1:]
        audio_file = io.BytesIO(audio)
        audio_file.name = f"audio.{ext}"

        kwargs: dict = {"model": "whisper-1", "file": audio_file}
        if language:
            kwargs["language"] = language
        if hotwords:
            # The API's equivalent of a vocabulary hint.
            kwargs["prompt"] = hotwords
        # A lent server may answer only {"text"}, not verbose_json.
        kwargs["response_format"] = "json" if self._base_url else "verbose_json"

        response = self._client.audio.transcriptions.create(**kwargs)

        return TranscriptionResult(
            text=getattr(response, "text", str(response)),
            language=getattr(response, "language", None),
            confidence=None,
            duration_seconds=getattr(response, "duration", 0.0),
            segments=[],
        )

    def health(self) -> bool:
        return self._client is not None and bool(self._api_key or self._base_url)

    def supported_formats(self) -> List[str]:
        return ["mp3", "mp4", "mpeg", "mpga", "m4a", "wav", "webm"]
