"""Tests for Groq Cloud Whisper adapter."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from viralcut.core.exceptions import TranscriptionError
from viralcut.transcription.groq import transcribe_audio_groq


def test_transcribe_audio_groq_file_not_found(tmp_path: Path):
    with pytest.raises(TranscriptionError, match="Audio file not found"):
        transcribe_audio_groq(tmp_path / "nonexistent.wav", api_key="dummy_key")


@patch("httpx.Client")
def test_transcribe_audio_groq_success(mock_client_cls, tmp_path: Path):
    audio_file = tmp_path / "sample.wav"
    audio_file.write_bytes(b"RIFF dummy wav content")

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "text": "Hello world from Groq.",
        "language": "en",
        "duration": 2.5,
        "segments": [
            {
                "id": 0,
                "start": 0.0,
                "end": 2.5,
                "text": "Hello world from Groq.",
            }
        ],
        "words": [
            {"word": "Hello", "start": 0.0, "end": 0.5},
            {"word": "world", "start": 0.6, "end": 1.1},
            {"word": "from", "start": 1.2, "end": 1.5},
            {"word": "Groq.", "start": 1.6, "end": 2.4},
        ],
    }

    mock_client = MagicMock()
    mock_client.post.return_value = mock_response
    mock_client_cls.return_value.__enter__.return_value = mock_client

    transcript = transcribe_audio_groq(
        audio_file,
        api_key="gsk_test123",
        model="whisper-large-v3-turbo",
        source_hash="hash123",
    )

    assert transcript.language == "en"
    assert transcript.model == "whisper-large-v3-turbo"
    assert len(transcript.segments) == 1
    assert transcript.segments[0].text == "Hello world from Groq."
    assert len(transcript.segments[0].words) == 4
    assert transcript.segments[0].words[0].text == "Hello"
