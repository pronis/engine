"""Abstract base classes and data types for the speech subsystem."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Iterable, Iterator, List, Optional


@dataclass
class Segment:
    """A timed segment of transcribed text."""

    text: str
    start: float  # Start time in seconds
    end: float  # End time in seconds
    confidence: Optional[float] = None


@dataclass
class TranscriptionResult:
    """Result of a speech-to-text transcription."""

    text: str
    language: Optional[str] = None
    confidence: Optional[float] = None
    duration_seconds: float = 0.0
    segments: List[Segment] = field(default_factory=list)


def join_audio_chunks(chunks: Iterable[bytes]) -> bytes:
    """Join streamed audio chunks, tolerating a whole buffer passed as one."""
    if isinstance(chunks, (bytes, bytearray)):
        return bytes(chunks)
    return b"".join(chunks)


class SpeechBackend(ABC):
    """Abstract base class for speech-to-text backends."""

    backend_id: str = ""
    # True only where ``transcribe_stream`` is overridden with a decoder that
    # emits before the whole utterance is decoded; the default wrapper is not
    # streaming and callers choosing a low-latency path must be able to tell.
    supports_streaming: bool = False
    supports_hotwords: bool = False

    @abstractmethod
    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio bytes to text.

        ``hotwords`` is an optional vocabulary hint, e.g. the assistant's name
        for wake-word detection. The HTTP route forwards it only to backends
        that declare `supports_hotwords`.
        """

    def transcribe_stream(
        self,
        audio_chunks: Iterable[bytes],
        *,
        format: str = "wav",
        language: Optional[str] = None,
    ) -> Iterator[TranscriptionResult]:
        """Yield results as they are decoded, each one a longer transcript.

        The last value yielded always equals ``transcribe`` over the same
        audio. The default drains the chunks and yields that single
        whole-buffer result, so a batch-only backend needs no changes.
        """
        yield self.transcribe(
            join_audio_chunks(audio_chunks), format=format, language=language
        )

    @abstractmethod
    def health(self) -> bool:
        """Check if the backend is ready."""

    @abstractmethod
    def supported_formats(self) -> List[str]:
        """Return list of supported audio formats."""


__all__ = [
    "Segment",
    "SpeechBackend",
    "TranscriptionResult",
    "join_audio_chunks",
]
