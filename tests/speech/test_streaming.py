"""Streaming variants on the speech ABCs, and stopping playback."""

from __future__ import annotations

import os
import sys
import types
from typing import Any, Iterator, List

import pytest

from openjarvis.speech._stubs import (
    SpeechBackend,
    TranscriptionResult,
    join_audio_chunks,
)
from openjarvis.speech.tts import TTSBackend, TTSResult


class _BatchSpeechBackend(SpeechBackend):
    """A backend written before streaming existed: batch methods only."""

    backend_id = "batch-stt"

    def __init__(self) -> None:
        self.calls: List[dict] = []

    def transcribe(self, audio, *, format="wav", language=None):  # noqa: A002
        self.calls.append({"audio": audio, "format": format, "language": language})
        return TranscriptionResult(text="hello", language=language or "en")

    def health(self) -> bool:
        return True

    def supported_formats(self) -> List[str]:
        return ["wav"]


class _BatchTTSBackend(TTSBackend):
    """A backend written before streaming existed: batch methods only."""

    backend_id = "batch-tts"

    def __init__(self) -> None:
        self.calls: List[dict] = []

    def synthesize(self, text, *, voice_id="", speed=1.0, output_format="mp3"):
        self.calls.append(
            {
                "text": text,
                "voice_id": voice_id,
                "speed": speed,
                "output_format": output_format,
            }
        )
        return TTSResult(audio=b"audio", format=output_format, voice_id=voice_id)

    def available_voices(self) -> List[str]:
        return ["v1"]

    def health(self) -> bool:
        return True


def test_join_audio_chunks_tolerates_a_whole_buffer() -> None:
    assert join_audio_chunks([b"ab", b"cd"]) == b"abcd"
    assert join_audio_chunks(b"abcd") == b"abcd"


def test_batch_speech_backend_streams_one_whole_buffer_result() -> None:
    backend = _BatchSpeechBackend()

    results = list(
        backend.transcribe_stream([b"ab", b"cd"], format="ogg", language="fr")
    )

    assert [r.text for r in results] == ["hello"]
    assert backend.calls == [{"audio": b"abcd", "format": "ogg", "language": "fr"}]
    assert backend.supports_streaming is False

    # A caller holding the whole buffer already may hand it over as one.
    list(backend.transcribe_stream(b"abcd"))
    assert backend.calls[-1]["audio"] == b"abcd"


def test_batch_tts_backend_streams_one_whole_buffer_result() -> None:
    backend = _BatchTTSBackend()

    results = list(
        backend.synthesize_stream("hi", voice_id="v1", speed=1.5, output_format="wav")
    )

    assert [r.audio for r in results] == [b"audio"]
    assert backend.calls == [
        {"text": "hi", "voice_id": "v1", "speed": 1.5, "output_format": "wav"}
    ]
    assert backend.supports_streaming is False


def _backend_classes(modules, base):
    """Every concrete backend class shipped in the tree, by module."""
    import importlib

    found = []
    for name in modules:
        module = importlib.import_module(f"openjarvis.speech.{name}")
        found += [
            obj
            for obj in vars(module).values()
            if isinstance(obj, type) and issubclass(obj, base) and obj is not base
        ]
    return found


def test_shipped_speech_backends_keep_their_batch_path() -> None:
    classes = _backend_classes(
        ("faster_whisper", "openai_whisper", "deepgram"), SpeechBackend
    )

    assert len(classes) == 3
    for cls in classes:
        inherits_default = cls.transcribe_stream is SpeechBackend.transcribe_stream
        assert inherits_default != bool(cls.supports_streaming), cls.backend_id


def test_shipped_tts_backends_keep_their_batch_path() -> None:
    classes = _backend_classes(
        ("cartesia_tts", "kokoro_tts", "openai_tts"), TTSBackend
    )

    assert len(classes) == 3
    for cls in classes:
        inherits_default = cls.synthesize_stream is TTSBackend.synthesize_stream
        assert inherits_default != bool(cls.supports_streaming), cls.backend_id


# ---------------------------------------------------------------------------
# Faster-Whisper: partial transcripts as segments are decoded
# ---------------------------------------------------------------------------


class _FakeInfo:
    language = "en"
    language_probability = 0.9
    duration = 2.0


def _fake_whisper_model(paths: List[str]) -> Any:
    segments = [
        types.SimpleNamespace(text=" one", start=0.0, end=1.0),
        types.SimpleNamespace(text=" two", start=1.0, end=2.0),
    ]

    class _Model:
        def transcribe(self, path, **kwargs):
            paths.append(path)
            assert os.path.exists(path)
            return iter(segments), _FakeInfo()

    return _Model()


def _whisper_backend(monkeypatch, paths: List[str]):
    from openjarvis.speech.faster_whisper import FasterWhisperBackend

    backend = FasterWhisperBackend()
    monkeypatch.setattr(
        backend, "_ensure_model", lambda: _fake_whisper_model(paths), raising=True
    )
    return backend


def test_faster_whisper_streams_growing_transcripts(monkeypatch) -> None:
    paths: List[str] = []
    backend = _whisper_backend(monkeypatch, paths)

    results = list(backend.transcribe_stream([b"RIFF", b"data"]))

    assert [r.text for r in results] == ["", "one", "one two"]
    assert results[0].language == "en"
    assert [len(r.segments) for r in results] == [0, 1, 2]
    assert not os.path.exists(paths[0])


def test_faster_whisper_stream_ends_at_the_batch_result(monkeypatch) -> None:
    paths: List[str] = []
    backend = _whisper_backend(monkeypatch, paths)

    streamed = list(backend.transcribe_stream([b"RIFF", b"data"]))[-1]
    batch = backend.transcribe(b"RIFFdata")

    assert streamed == batch
    assert batch.text == "one two"
    assert batch.duration_seconds == 2.0
    assert batch.confidence == 0.9


def test_faster_whisper_stream_abandoned_early_removes_the_temp_file(
    monkeypatch,
) -> None:
    paths: List[str] = []
    backend = _whisper_backend(monkeypatch, paths)

    stream: Iterator[TranscriptionResult] = backend.transcribe_stream([b"RIFF"])
    next(stream)
    stream.close()

    assert not os.path.exists(paths[0])


def test_faster_whisper_stream_records_the_failure(monkeypatch) -> None:
    from openjarvis.speech.faster_whisper import FasterWhisperBackend

    backend = FasterWhisperBackend()

    def _boom():
        raise RuntimeError("model gone")

    monkeypatch.setattr(backend, "_ensure_model", _boom, raising=True)

    with pytest.raises(RuntimeError, match="model gone"):
        list(backend.transcribe_stream([b"RIFF"]))
    assert backend.last_error() == "model gone"


# ---------------------------------------------------------------------------
# Kokoro: one encoded chunk per rendered phrase
# ---------------------------------------------------------------------------


def _install_fake_kokoro(monkeypatch, phrases: int) -> List[dict]:
    import numpy as np

    calls: List[dict] = []

    class FakeKModel:
        def __init__(self, **kwargs):
            pass

        def to(self, device):
            return self

        def eval(self):
            return self

    class FakeKPipeline:
        def __init__(self, lang_code, model, **kwargs):
            self.lang_code = lang_code

        def __call__(self, text, voice, speed):
            calls.append({"text": text, "voice": voice, "speed": speed})
            for _ in range(phrases):
                yield (None, None, np.zeros(2400, dtype=np.float32))

    monkeypatch.setitem(
        sys.modules,
        "kokoro",
        types.SimpleNamespace(KModel=FakeKModel, KPipeline=FakeKPipeline),
    )

    def _fake_sf_write(buf, _samples, _sr, format=None):  # noqa: A002
        buf.write(b"CHUNK")

    monkeypatch.setitem(
        sys.modules, "soundfile", types.SimpleNamespace(write=_fake_sf_write)
    )
    return calls


def test_kokoro_streams_one_result_per_phrase(monkeypatch) -> None:
    from openjarvis.speech.kokoro_tts import KokoroTTSBackend

    calls = _install_fake_kokoro(monkeypatch, phrases=3)
    backend = KokoroTTSBackend()

    results = list(backend.synthesize_stream("hello there", voice_id="af_heart"))

    assert len(results) == 3
    assert b"".join(r.audio for r in results) == b"CHUNK" * 3
    assert {r.duration_seconds for r in results} == {0.1}
    assert results[0].metadata == {"backend": "kokoro", "lang_code": "a"}
    assert calls == [{"text": "hello there", "voice": "af_heart", "speed": 1.0}]


def test_kokoro_stream_routes_the_voice_to_its_language(monkeypatch) -> None:
    from openjarvis.speech.kokoro_tts import KokoroTTSBackend

    _install_fake_kokoro(monkeypatch, phrases=1)
    backend = KokoroTTSBackend()

    result = next(backend.synthesize_stream("你好", voice_id="zf_xiaoxiao"))

    assert result.metadata["lang_code"] == "z"
    assert result.voice_id == "zf_xiaoxiao"


# ---------------------------------------------------------------------------
# Playback: stop() and the non-blocking path it needs
# ---------------------------------------------------------------------------


def _install_playback(monkeypatch) -> dict:
    events: dict = {"play": 0, "wait": 0, "stop": 0}

    fake_sd = types.SimpleNamespace(
        play=lambda data, sr: events.__setitem__("play", events["play"] + 1),
        wait=lambda: events.__setitem__("wait", events["wait"] + 1),
        stop=lambda: events.__setitem__("stop", events["stop"] + 1),
    )
    fake_sf = types.SimpleNamespace(read=lambda buf, dtype: ([0.0], 24000))
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    return events


def test_play_wav_still_blocks_by_default(monkeypatch) -> None:
    from openjarvis.speech.voice_io import play_wav

    events = _install_playback(monkeypatch)
    play_wav(b"RIFF")

    assert events == {"play": 1, "wait": 1, "stop": 0}


def test_play_wav_can_return_before_the_audio_ends(monkeypatch) -> None:
    from openjarvis.speech.voice_io import play_wav

    events = _install_playback(monkeypatch)
    play_wav(b"RIFF", blocking=False)

    assert events == {"play": 1, "wait": 0, "stop": 0}


def test_stop_playback_stops_the_device(monkeypatch) -> None:
    from openjarvis.speech.voice_io import stop_playback

    events = _install_playback(monkeypatch)
    stop_playback()

    assert events["stop"] == 1


def test_stop_playback_without_an_audio_stack_is_a_no_op(monkeypatch) -> None:
    from openjarvis.speech.voice_io import stop_playback

    monkeypatch.setitem(sys.modules, "sounddevice", None)

    stop_playback()  # no ImportError, nothing to stop
