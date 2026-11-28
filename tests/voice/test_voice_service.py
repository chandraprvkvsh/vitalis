"""The upload pipeline: private 0600 temp file, deleted in finally on every outcome, one at a time, timeout."""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import pytest
from voicehelpers import runtime_files, seg, wav_bytes, webm_stub

from vitalis import paths
from vitalis.voice import service as svc
from vitalis.voice.stt import FakeTranscriber
from vitalis.voice.types import AudioInvalid, Busy, EngineError, ModelMissing, Timeout


def make(fake: FakeTranscriber, **kw: float) -> svc.VoiceService:
    return svc.VoiceService(fake, **kw)


def test_good_run_returns_the_text_and_leaves_no_file() -> None:
    out = make(FakeTranscriber(text="my weight was seventy two kilograms")).transcribe(webm_stub(), "audio/webm")
    assert out.text == "my weight was seventy two kilograms"
    assert runtime_files() == []


def test_the_temp_file_is_private_while_it_exists() -> None:
    seen: list[tuple[int, int, str, Path]] = []

    def look(p: Path) -> None:
        info = p.lstat()
        seen.append((stat.S_IMODE(info.st_mode), stat.S_IMODE(p.parent.lstat().st_mode), p.name, p))

    make(FakeTranscriber(text="x", on_call=look)).transcribe(webm_stub(), "audio/webm")
    mode, dir_mode, name, path = seen[0]
    assert mode == 0o600 and dir_mode == 0o700
    assert name.endswith(".webm") and path.parent == paths.runtime_dir()
    assert not path.exists()


def test_the_name_is_random_not_chosen_by_the_client() -> None:
    names: list[str] = []
    fake = FakeTranscriber(text="x", on_call=lambda p: names.append(p.name))
    for _ in range(3):
        make(fake).transcribe(webm_stub(), "audio/webm")
    assert len(set(names)) == 3


@pytest.mark.parametrize(
    "error", [RuntimeError("secret words"), EngineError("nope"), ModelMissing("setup"), KeyboardInterrupt()]
)
def test_temp_file_is_removed_when_the_engine_fails(error: BaseException) -> None:
    fake = FakeTranscriber(text="x", error=error)
    with pytest.raises((EngineError, ModelMissing)) as err:
        make(fake).transcribe(webm_stub(), "audio/webm")
    assert "secret words" not in err.value.public
    assert runtime_files() == []


def test_rejected_uploads_never_reach_the_engine_or_disk() -> None:
    fake = FakeTranscriber(text="x")
    for body, ctype in [(b"", "audio/webm"), (b"junk" * 20, "audio/webm"), (webm_stub(), "text/plain")]:
        with pytest.raises(AudioInvalid):
            make(fake).transcribe(body, ctype)
    assert fake.calls == 0 and runtime_files() == []


def test_the_scratch_folder_must_not_be_a_symlink(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    service = svc.VoiceService(FakeTranscriber(text="x"), run_dir=lambda: link)
    with pytest.raises(EngineError):
        service.transcribe(webm_stub(), "audio/webm")
    assert list(target.iterdir()) == []


def test_busy_when_a_recording_is_in_progress() -> None:
    gate, started = threading.Event(), threading.Event()
    fake = FakeTranscriber(text="x", on_call=lambda _p: (started.set(), gate.wait(5)))
    service = make(fake)
    t = threading.Thread(target=lambda: service.transcribe(webm_stub(), "audio/webm"))
    t.start()
    assert started.wait(5)
    with pytest.raises(Busy):
        service.transcribe(webm_stub(), "audio/webm")
    gate.set()
    t.join(5)
    assert runtime_files() == []
    make(FakeTranscriber(text="y")).transcribe(webm_stub(), "audio/webm")


def test_timeout_is_reported_and_the_file_goes_when_the_worker_ends() -> None:
    gate = threading.Event()
    service = make(FakeTranscriber(text="x", on_call=lambda _p: gate.wait(5)), timeout_s=0.2)
    with pytest.raises(Timeout):
        service.transcribe(webm_stub(), "audio/webm")
    gate.set()
    for _ in range(50):
        if not runtime_files():
            break
        threading.Event().wait(0.05)
    assert runtime_files() == []


def test_junk_text_from_silence_is_dropped() -> None:
    out = make(FakeTranscriber(segments=[seg("Thanks for watching!")])).transcribe(webm_stub(), "audio/webm")
    assert out.text == ""


def test_a_transcript_over_the_length_cap_is_refused() -> None:
    with pytest.raises(AudioInvalid) as err:
        make(FakeTranscriber(text="x", duration_s=500.0)).transcribe(webm_stub(), "audio/webm")
    assert err.value.code == "too_long"


def test_wav_roundtrip_through_the_service() -> None:
    out = make(FakeTranscriber(text="hello")).transcribe(wav_bytes(0.3), "audio/wav")
    assert out.text == "hello" and os.listdir(paths.runtime_dir()) == []
