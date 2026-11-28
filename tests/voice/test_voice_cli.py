"""`vitalis transcribe <file>`: the same checks and engine as the web route, on a file you name."""

from __future__ import annotations

from pathlib import Path

import pytest
from voicehelpers import runtime_files, wav_bytes, webm_stub

from vitalis import cli
from vitalis.voice import cli as voice_cli
from vitalis.voice import service
from vitalis.voice.stt import FakeTranscriber
from vitalis.voice.types import ModelMissing


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = cli.main(args)
    out = capsys.readouterr()
    return code, out.out, out.err


def use(monkeypatch: pytest.MonkeyPatch, fake: FakeTranscriber) -> None:
    monkeypatch.setattr(service, "default_transcriber", lambda: fake)


def test_transcribe_prints_the_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "a.wav"
    f.write_bytes(wav_bytes(0.3))
    use(monkeypatch, FakeTranscriber(text="I weighed seventy two kilograms"))
    assert run(["transcribe", str(f)], capsys) == (0, "I weighed seventy two kilograms\n", "")
    assert runtime_files() == []


def test_missing_file_is_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["transcribe", "/no/such/file.wav"], capsys)
    assert code == 2 and "no such file" in err


def test_not_audio_is_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "x.wav"
    f.write_bytes(b"#!/bin/sh\n" * 20)
    fake = FakeTranscriber(text="x")
    use(monkeypatch, fake)
    assert run(["transcribe", str(f)], capsys)[0] == 2 and fake.calls == 0


def test_too_large_is_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "big.webm"
    f.write_bytes(webm_stub(5 * 1024 * 1024 + 1))
    fake = FakeTranscriber(text="x")
    use(monkeypatch, fake)
    code, _, err = run(["transcribe", str(f)], capsys)
    assert code == 2 and "5 MB" in err and fake.calls == 0


def test_model_missing_is_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "a.wav"
    f.write_bytes(wav_bytes(0.3))
    use(monkeypatch, FakeTranscriber(text="x", error=ModelMissing("one-time setup needed")))
    code, _, err = run(["transcribe", str(f)], capsys)
    assert code == 3 and "one-time setup" in err


def test_engine_failure_is_exit_1_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "a.wav"
    f.write_bytes(wav_bytes(0.3))
    use(monkeypatch, FakeTranscriber(text="x", error=RuntimeError("secret")))
    code, _, err = run(["transcribe", str(f)], capsys)
    assert code == 1 and "secret" not in err and runtime_files() == []


def test_silence_is_exit_0_with_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    f = tmp_path / "a.wav"
    f.write_bytes(wav_bytes(0.3))
    use(monkeypatch, FakeTranscriber(text=None))
    code, out, err = run(["transcribe", str(f)], capsys)
    assert (code, out) == (0, "") and "Didn't catch anything" in err


def test_the_command_is_listed_in_help_and_cli_module_is_importable() -> None:
    assert "transcribe" in cli.build_parser().format_help()
    assert voice_cli.transcribe_file
