"""Faster-Whisper speech-to-text backend (local, CTranslate2-based)."""

from __future__ import annotations

import logging
import os
import tempfile
from inspect import signature
from typing import Any, Iterable, Iterator, List, Optional, Sequence, Tuple

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import (
    Segment,
    SpeechBackend,
    TranscriptionResult,
    join_audio_chunks,
)

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment, misc]

try:
    import ctranslate2
except ImportError:
    ctranslate2 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


@SpeechRegistry.register("faster-whisper")
class FasterWhisperBackend(SpeechBackend):
    """Local speech-to-text using Faster-Whisper (CTranslate2)."""

    backend_id = "faster-whisper"
    # CTranslate2 decodes segment by segment, so partial transcripts are real.
    supports_streaming = True
    supports_hotwords = True

    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "float16",
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._model: Optional[WhisperModel] = None
        self._last_error: Optional[str] = None
        self._load_error: Optional[str] = None

    def _resolve_compute_type(self) -> str:
        """Pick a CTranslate2 compute type supported by the configured device."""
        if ctranslate2 is None:
            return self._compute_type

        try:
            supported = set(ctranslate2.get_supported_compute_types(self._device))
        except Exception as exc:
            logger.debug(
                "Could not inspect CTranslate2 compute types for %s: %s",
                self._device,
                exc,
            )
            return self._compute_type

        if self._compute_type in supported:
            return self._compute_type

        preferences = (
            ("int8", "float32", "int8_float32", "int16")
            if self._compute_type == "float16"
            else ("float32", "int8", "int8_float32", "int16")
        )
        fallback = next((value for value in preferences if value in supported), None)
        if fallback is None:
            return self._compute_type

        logger.warning(
            "CTranslate2 compute_type=%r is not supported on device=%r; "
            "using %r instead",
            self._compute_type,
            self._device,
            fallback,
        )
        return fallback

    def _ensure_model(self) -> WhisperModel:
        """Lazy-load the Whisper model on first use."""
        if self._model is None:
            if WhisperModel is None:
                self._last_error = (
                    "faster-whisper is not installed. "
                    "Install with: uv sync --extra desktop"
                )
                raise ImportError(self._last_error)
            compute_type = self._resolve_compute_type()
            try:
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=compute_type,
                )
            except Exception as exc:
                self._load_error = str(exc)
                raise
            self._load_error = None
        self._last_error = None
        return self._model

    def _decode(
        self,
        audio: bytes,
        format: str,
        language: Optional[str],
        hotwords: Optional[str] = None,
    ) -> Iterator[Tuple[Any, Sequence[Any]]]:
        """Yield ``(info, segments so far)`` as Faster-Whisper decodes.

        The first value carries the detected language before any segment is
        ready; each later one appends the segment just decoded. Closing the
        generator early still removes the temp file.
        """
        model = self._ensure_model()

        # Write audio to a temp file (faster-whisper needs a file path).
        # delete=False + manual unlink: on Windows an open
        # NamedTemporaryFile holds an exclusive handle, so PyAV's reopen
        # of tmp.name inside model.transcribe() fails with EACCES.
        suffix = f".{format}" if not format.startswith(".") else format
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        try:
            with tmp:
                tmp.write(audio)

            kwargs: dict = {}
            if language:
                kwargs["language"] = language
            # Older supported Faster-Whisper releases lack this keyword.
            if hotwords and "hotwords" in signature(model.transcribe).parameters:
                # A vocabulary hint fixes names Whisper otherwise mishears
                # ("Jarvis" -> "Charis", "Service"). On its own it can make the
                # model "hear" the hinted word in noise, so it always comes
                # with the VAD filter (#1301).
                kwargs["hotwords"] = hotwords
                kwargs["vad_filter"] = True

            segments_iter, info = model.transcribe(tmp.name, **kwargs)
            collected: List[Any] = []
            yield info, collected
            for segment in segments_iter:
                collected.append(segment)
                yield info, collected
        finally:
            try:
                os.unlink(tmp.name)
            except OSError as unlink_exc:
                logger.debug(
                    "Could not remove temp audio file %s: %s",
                    tmp.name,
                    unlink_exc,
                )

    @staticmethod
    def _build_result(info: Any, segments_list: Sequence[Any]) -> TranscriptionResult:
        text = "".join(seg.text for seg in segments_list).strip()
        segments = [
            Segment(
                text=seg.text.strip(),
                start=seg.start,
                end=seg.end,
                confidence=None,
            )
            for seg in segments_list
        ]
        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", None),
            confidence=getattr(info, "language_probability", None),
            duration_seconds=getattr(info, "duration", 0.0),
            segments=segments,
        )

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        hotwords: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio bytes using Faster-Whisper."""
        info: Any = None
        segments_list: Sequence[Any] = []
        try:
            for info, segments_list in self._decode(
                audio, format, language, hotwords
            ):
                pass
        except Exception as exc:
            self._last_error = str(exc)
            raise

        self._last_error = None
        return self._build_result(info, segments_list)

    def transcribe_stream(
        self,
        audio_chunks: Iterable[bytes],
        *,
        format: str = "wav",
        language: Optional[str] = None,
    ) -> Iterator[TranscriptionResult]:
        """Yield the transcript so far after each decoded segment."""
        audio = join_audio_chunks(audio_chunks)
        decoder = self._decode(audio, format, language)
        try:
            for info, segments_list in decoder:
                self._last_error = None
                yield self._build_result(info, segments_list)
        except Exception as exc:
            self._last_error = str(exc)
            raise
        finally:
            decoder.close()

    def health(self) -> bool:
        """Whether the model can be used, without loading it.

        Loading here would hold the GPU (its memory, and the card kept awake)
        from serve start in a process that may never transcribe; the model
        loads on the first clip, and a failed load turns health off.
        """
        if WhisperModel is None:
            self._last_error = (
                "faster-whisper is not installed. "
                "Install with: uv sync --extra desktop"
            )
            return False
        if self._load_error is not None:
            self._last_error = self._load_error
            return False
        return True

    def last_error(self) -> Optional[str]:
        """Return the last model load or transcription error, if any."""
        return self._last_error

    def supported_formats(self) -> List[str]:
        """Supported audio formats (same as ffmpeg/Whisper)."""
        return ["wav", "mp3", "m4a", "ogg", "flac", "webm"]
