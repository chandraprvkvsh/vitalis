"""Real-engine smoke test (marker `voice`, excluded by default): runs only if the pinned model is present.

Point VITALIS_VOICE_MODEL_DIR at the verified model directory, or install it in the app data dir. The audio is a
machine-generated WAV (espeak-ng, see make_fixtures.py): no person is recorded.

    VITALIS_VOICE_MODEL_DIR=... scripts/test.sh -m voice tests/voice/test_voice_real_engine.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from voicehelpers import FIXTURES

from vitalis.voice import model_setup
from vitalis.voice.service import VoiceService
from vitalis.voice.stt import FasterWhisperTranscriber

pytestmark = pytest.mark.voice


def real_model_dir() -> Path:
    """The autouse fixture redirects XDG, so rebuild the real location from the saved value or HOME."""
    saved = os.environ.get("VITALIS_REAL_VOICE_MODEL_DIR") or os.environ.get("VITALIS_VOICE_MODEL_DIR")
    if saved and os.path.isabs(saved):
        return Path(saved)
    return Path(os.path.expanduser("~")) / ".local" / "share" / "vitalis" / "models" / "base.en"


@pytest.fixture
def engine() -> FasterWhisperTranscriber:
    d = real_model_dir()
    if model_setup.verify_dir(d, model_setup.PINNED_FILES, quick=True):
        pytest.skip("the pinned speech model is not present; set VITALIS_VOICE_MODEL_DIR to the verified folder")
    pytest.importorskip("faster_whisper")
    return FasterWhisperTranscriber(model_path=d, cpu_threads=2)


def test_the_model_directory_passes_the_full_checksum_check() -> None:
    d = real_model_dir()
    if model_setup.verify_dir(d, model_setup.PINNED_FILES, quick=True):
        pytest.skip("the pinned speech model is not present")
    assert model_setup.verify_dir(d, model_setup.PINNED_FILES) == []


def test_generated_tone_transcribes_without_crashing(engine: FasterWhisperTranscriber) -> None:
    out = VoiceService(engine).transcribe((FIXTURES / "tone_3s.wav").read_bytes(), "audio/wav")
    assert isinstance(out.text, str)


def test_generated_speech_wav_gives_health_words(engine: FasterWhisperTranscriber) -> None:
    out = VoiceService(engine).transcribe((FIXTURES / "speech_weight.wav").read_bytes(), "audio/wav")
    text = out.text.lower()
    assert text.strip() and ("kilogram" in text or "weigh" in text or "seventy" in text or "72" in text), text
