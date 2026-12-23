"""Tests for OpenAI Whisper API speech backend."""

from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import TranscriptionResult
from openjarvis.speech.openai_whisper import OpenAIWhisperBackend


@pytest.fixture(autouse=True)
def _register_openai_whisper():
    """Re-register after any registry clear."""
    if not SpeechRegistry.contains("openai"):
        SpeechRegistry.register_value("openai", OpenAIWhisperBackend)


def test_openai_whisper_registers():
    assert SpeechRegistry.contains("openai")


@pytest.mark.parametrize("hotwords", [None, "Jarvis"])
def test_openai_whisper_transcribe(hotwords):
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Hello from OpenAI"
    mock_response.language = "en"
    mock_response.duration = 2.0
    mock_client.audio.transcriptions.create.return_value = mock_response

    with patch("openjarvis.speech.openai_whisper.OpenAI", return_value=mock_client):
        from openjarvis.speech.openai_whisper import OpenAIWhisperBackend

        backend = OpenAIWhisperBackend(api_key="test-key")
        result = backend.transcribe(b"fake audio", format="wav", hotwords=hotwords)

        assert isinstance(result, TranscriptionResult)
        assert result.text == "Hello from OpenAI"
        assert result.language == "en"
        kwargs = mock_client.audio.transcriptions.create.call_args.kwargs
        if hotwords is None:
            assert "prompt" not in kwargs
        else:
            assert kwargs["prompt"] == hotwords


def test_openai_whisper_health():
    with patch("openjarvis.speech.openai_whisper.OpenAI"):
        from openjarvis.speech.openai_whisper import OpenAIWhisperBackend

        backend = OpenAIWhisperBackend(api_key="test-key")
        assert backend.health() is True


def test_openai_whisper_health_no_key():
    with patch("openjarvis.speech.openai_whisper.OpenAI"):
        from openjarvis.speech.openai_whisper import OpenAIWhisperBackend

        backend = OpenAIWhisperBackend.__new__(OpenAIWhisperBackend)
        backend._client = None
        backend._api_key = ""
        assert backend.health() is False


def test_openai_whisper_lent_server_needs_no_key_and_asks_plain_json():
    mock_client = MagicMock()
    mock_client.audio.transcriptions.create.return_value = MagicMock(
        spec=["text"], text="lent words"
    )
    base = "https://door.example.invalid:18710/v1"

    with patch(
        "openjarvis.speech.openai_whisper.OpenAI", return_value=mock_client
    ) as ctor:
        backend = OpenAIWhisperBackend(base_url=base)
        result = backend.transcribe(b"fake audio", format="webm")

    ctor.assert_called_once_with(api_key="unused", base_url=base)
    assert backend.health() is True
    assert result.text == "lent words"
    kwargs = mock_client.audio.transcriptions.create.call_args.kwargs
    assert kwargs["response_format"] == "json"


def test_a_door_behind_a_website_sign_in_is_called_with_the_device_token(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", "https://friend.example")
    with patch("openjarvis.speech.openai_whisper.OpenAI") as client:
        OpenAIWhisperBackend(base_url="https://friend.example/v1")
        assert client.call_args.kwargs["api_key"] == "pdt_abc"
        OpenAIWhisperBackend(base_url="https://other.example/v1")
        assert client.call_args.kwargs["api_key"] == "unused"


def test_the_device_token_wins_over_a_saved_openai_key_at_the_door(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-mine")
    monkeypatch.setenv("OPENJARVIS_DOOR_TOKEN", "pdt_abc")
    monkeypatch.setenv("OPENJARVIS_DOOR_URL", "https://friend.example")
    with patch("openjarvis.speech.openai_whisper.OpenAI") as client:
        OpenAIWhisperBackend(base_url="https://friend.example/v1")
        assert client.call_args.kwargs["api_key"] == "pdt_abc"
        OpenAIWhisperBackend(api_key="sk-arg", base_url="https://friend.example/v1")
        assert client.call_args.kwargs["api_key"] == "pdt_abc"
        OpenAIWhisperBackend(base_url="https://other.example/v1")
        assert client.call_args.kwargs["api_key"] == "sk-mine"
