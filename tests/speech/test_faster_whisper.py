"""Tests for Faster-Whisper speech backend."""

from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech.faster_whisper import FasterWhisperBackend


@pytest.fixture(autouse=True)
def _register_faster_whisper():
    """Re-register after any registry clear."""
    if not SpeechRegistry.contains("faster-whisper"):
        SpeechRegistry.register_value("faster-whisper", FasterWhisperBackend)


@pytest.fixture(autouse=True)
def _no_real_device_check():
    """The first clip's device check starts a child that loads a real model:
    every test gets a passing one unless it patches its own."""
    import subprocess

    with patch(
        "openjarvis.speech.faster_whisper.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, "", ""),
    ):
        yield


def test_faster_whisper_backend_registers():
    """Backend registers itself in SpeechRegistry."""
    assert SpeechRegistry.contains("faster-whisper")


def test_faster_whisper_transcribe():
    """Transcribe returns a TranscriptionResult."""
    from openjarvis.speech._stubs import TranscriptionResult

    mock_model = MagicMock()
    mock_segment = MagicMock()
    mock_segment.text = " Hello world"
    mock_segment.start = 0.0
    mock_segment.end = 1.2
    mock_segment.avg_logprob = -0.3

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    mock_model.transcribe.return_value = ([mock_segment], mock_info)

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend(model_size="base", device="cpu")
        result = backend.transcribe(b"fake audio bytes")

        assert isinstance(result, TranscriptionResult)
        assert result.text == "Hello world"
        assert result.language == "en"
        assert result.duration_seconds == 1.5


def test_faster_whisper_transcribe_temp_file_reopenable_and_removed():
    """The temp file must be closed before the model reads it, and gone after.

    On Windows, an open NamedTemporaryFile holds an exclusive handle, so
    PyAV's reopen of the path inside model.transcribe() fails with EACCES
    unless the file is closed first. Opening the path inside the mocked
    transcribe reproduces that failure mode on Windows.
    """
    import os

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        with open(path, "rb") as fh:
            seen["content"] = fh.read()
        return iter(()), mock_info

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"fake audio bytes")

    assert seen["content"] == b"fake audio bytes"
    assert not os.path.exists(seen["path"])


def test_faster_whisper_transcribe_removes_temp_file_on_error():
    """The temp file is cleaned up even when transcription fails."""
    import os

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        raise RuntimeError("decode failed")

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        with pytest.raises(RuntimeError, match="decode failed"):
            backend.transcribe(b"fake audio bytes")

    assert "path" in seen
    assert not os.path.exists(seen["path"])
    assert "decode failed" in (backend.last_error() or "")


def test_faster_whisper_falls_back_from_unsupported_float16():
    mock_model = MagicMock()

    with (
        patch(
            "openjarvis.speech.faster_whisper.WhisperModel",
            return_value=mock_model,
        ) as mock_whisper,
        patch(
            "openjarvis.speech.faster_whisper.ctranslate2",
            MagicMock(
                get_supported_compute_types=MagicMock(return_value={"float32", "int8"})
            ),
        ),
    ):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            compute_type="float16",
        )
        assert backend._ensure_model() is mock_model

    mock_whisper.assert_called_once_with("base", device="cpu", compute_type="int8")


def test_faster_whisper_missing_dependency_hint_uses_desktop_extra():
    with patch("openjarvis.speech.faster_whisper.WhisperModel", new=None):
        backend = FasterWhisperBackend()

        with pytest.raises(ImportError) as excinfo:
            backend._ensure_model()

    assert "uv sync --extra desktop" in str(excinfo.value)
    assert "uv sync --extra speech" not in str(excinfo.value)


def test_faster_whisper_health_no_model():
    """Health returns False before model is loaded."""
    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        new=None,
    ):
        backend = FasterWhisperBackend()
        assert backend.health() is False
        assert "uv sync --extra desktop" in (backend.last_error() or "")


def _probe_result(returncode=0, stderr=""):
    import subprocess

    return subprocess.CompletedProcess([], returncode, "", stderr)


_RUN = "openjarvis.speech.faster_whisper.subprocess.run"
_CUBLAS = "Traceback ...\nRuntimeError: Library libcublas.so.12 is not found\n"


def test_faster_whisper_health_checks_nothing_at_serve_start():
    """Discovery's probe neither loads the model nor starts the device check."""
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN) as run,
    ):
        assert FasterWhisperBackend().health() is True
        model_cls.assert_not_called()
        run.assert_not_called()


def test_faster_whisper_probe_script_compiles():
    from openjarvis.speech.faster_whisper import _PROBE

    compile(_PROBE, "<probe>", "exec")


def test_faster_whisper_first_clip_checks_the_device_once_in_a_child():
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN, return_value=_probe_result()) as run,
    ):
        backend = FasterWhisperBackend("small", "cuda", "int8", idle_unload_seconds=0)
        backend._ensure_model()
        backend._ensure_model()
        run.assert_called_once()
        assert run.call_args.args[0][-3:] == ["small", "cuda", "int8"]
        assert model_cls.call_args.kwargs["device"] == "cuda"


def test_faster_whisper_auto_falls_back_to_cpu_when_the_gpu_cannot_decode():
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN, side_effect=[_probe_result(1, _CUBLAS), _probe_result()]) as run,
    ):
        backend = FasterWhisperBackend(idle_unload_seconds=0)
        backend._ensure_model()
        assert [c.args[0][-2] for c in run.call_args_list] == ["auto", "cpu"]
        assert model_cls.call_args.kwargs["device"] == "cpu"
        ok, detail = backend.verify()
        assert ok is True
        assert detail == (
            "base on cpu (GPU failed: "
            "RuntimeError: Library libcublas.so.12 is not found)"
        )


def test_faster_whisper_an_explicit_gpu_does_not_fall_back():
    """device = "cuda" is a choice: its failure is reported, not overridden."""
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN, return_value=_probe_result(1, _CUBLAS)) as run,
    ):
        backend = FasterWhisperBackend(device="cuda")
        with pytest.raises(RuntimeError, match="libcublas"):
            backend.transcribe(b"RIFF")
        run.assert_called_once()
        model_cls.assert_not_called()
        assert backend.health() is False
        assert backend.verify() == (
            False,
            "RuntimeError: Library libcublas.so.12 is not found",
        )


def test_faster_whisper_slow_check_is_not_a_failure():
    import subprocess

    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN, side_effect=subprocess.TimeoutExpired("python", 120)),
    ):
        backend = FasterWhisperBackend(idle_unload_seconds=0)
        backend._ensure_model()
        assert model_cls.call_args.kwargs["device"] == "auto"
        assert backend.health() is True


def test_faster_whisper_load_error_at_first_clip_turns_health_off():
    with (
        patch(
            "openjarvis.speech.faster_whisper.WhisperModel",
            side_effect=RuntimeError("out of memory"),
        ),
        patch(_RUN, return_value=_probe_result()),
    ):
        backend = FasterWhisperBackend(idle_unload_seconds=0)
        with pytest.raises(RuntimeError):
            backend.transcribe(b"RIFF")
        assert backend.health() is False
        assert "out of memory" in (backend.last_error() or "")


def test_faster_whisper_health_survives_a_bad_clip():
    """A clip that fails to decode says nothing about whether the model loads."""
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel") as model_cls,
        patch(_RUN, return_value=_probe_result()),
    ):
        model_cls.return_value.transcribe.side_effect = ValueError("bad audio")
        backend = FasterWhisperBackend(idle_unload_seconds=0)
        with pytest.raises(ValueError):
            backend.transcribe(b"RIFF")
        assert backend.health() is True


def test_faster_whisper_unloads_after_idle_and_each_use_resets_it():
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel"),
        patch("openjarvis.speech.faster_whisper.threading.Timer") as timer_cls,
    ):
        backend = FasterWhisperBackend(idle_unload_seconds=300)
        backend._ensure_model()
        backend._ensure_model()
        assert timer_cls.call_args.args[0] == 300
        timer_cls.return_value.cancel.assert_called_once()
        timer_cls.call_args.args[1]()
        assert backend._model is None


def test_faster_whisper_idle_unload_zero_keeps_the_model():
    with (
        patch("openjarvis.speech.faster_whisper.WhisperModel"),
        patch("openjarvis.speech.faster_whisper.threading.Timer") as timer_cls,
    ):
        backend = FasterWhisperBackend(idle_unload_seconds=0)
        backend._ensure_model()
        timer_cls.assert_not_called()
        assert backend._model is not None


def test_faster_whisper_supported_formats():
    """Backend supports standard audio formats."""
    with patch("openjarvis.speech.faster_whisper.WhisperModel"):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend.__new__(FasterWhisperBackend)
        formats = backend.supported_formats()
        assert "wav" in formats
        assert "mp3" in formats
        assert "webm" in formats


def _mock_model():
    model = MagicMock()
    info = MagicMock(language="en", language_probability=0.9, duration=1.0)
    model.transcribe.return_value = ([], info)
    return model


def test_faster_whisper_hotwords_enable_vad_filter():
    """A vocabulary hint is forwarded, always together with the VAD filter.

    Hotwords alone can make Whisper "hear" the hinted word in noise (#1301).
    """
    model = _mock_model()
    response = model.transcribe.return_value
    calls = []

    def transcribe(path, *, hotwords=None, vad_filter=False):
        calls.append((hotwords, vad_filter))
        return response

    model.transcribe = transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"audio", hotwords="Jarvis")

    assert calls == [("Jarvis", True)]


def test_faster_whisper_older_model_accepts_audio_without_unsupported_hint():
    model = _mock_model()
    response = model.transcribe.return_value
    calls = []

    def transcribe(path, *, language=None):
        calls.append(language)
        return response

    model.transcribe = transcribe
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        result = backend.transcribe(b"audio", language="en", hotwords="Jarvis")

    assert calls == ["en"]
    assert result.language == "en"


def test_faster_whisper_without_hotwords_keeps_defaults():
    model = _mock_model()
    with patch("openjarvis.speech.faster_whisper.WhisperModel", return_value=model):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"audio", language="en")

    assert model.transcribe.call_args.kwargs == {"language": "en"}
