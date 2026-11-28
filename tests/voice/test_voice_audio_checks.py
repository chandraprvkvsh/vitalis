"""Upload checks before any byte is decoded: empty, size, content type, magic bytes, WAV length, path tricks."""

from __future__ import annotations

import pytest
from voicehelpers import mp4_stub, ogg_stub, wav_bytes, webm_stub

from vitalis.voice import audio
from vitalis.voice.types import AudioInvalid


def code_of(body: bytes, ctype: str) -> str:
    with pytest.raises(AudioInvalid) as err:
        audio.validate_upload(body, ctype)
    return err.value.code


def test_limits_are_the_documented_ones() -> None:
    assert audio.MAX_BYTES == 5 * 1024 * 1024 and audio.MAX_SECONDS == 120


@pytest.mark.parametrize(
    ("body", "ctype", "kind"),
    [
        (webm_stub(), "audio/webm", "webm"),
        (webm_stub(), "audio/webm;codecs=opus", "webm"),
        (ogg_stub(), "audio/ogg", "ogg"),
        (mp4_stub(), "audio/mp4", "mp4"),
        (wav_bytes(0.2), "audio/wav", "wav"),
        (wav_bytes(0.2), "audio/x-wav", "wav"),
    ],
)
def test_accepted(body: bytes, ctype: str, kind: str) -> None:
    assert audio.validate_upload(body, ctype) == kind


def test_empty_is_400() -> None:
    with pytest.raises(AudioInvalid) as err:
        audio.validate_upload(b"", "audio/webm")
    assert (err.value.code, err.value.status) == ("empty", 400)


def test_oversize_is_413() -> None:
    with pytest.raises(AudioInvalid) as err:
        audio.validate_upload(webm_stub(audio.MAX_BYTES + 1), "audio/webm")
    assert (err.value.code, err.value.status) == ("too_large", 413)


def test_exactly_at_the_cap_is_allowed() -> None:
    assert audio.validate_upload(webm_stub(audio.MAX_BYTES), "audio/webm") == "webm"


@pytest.mark.parametrize(
    "ctype",
    ["", "text/html", "application/json", "application/octet-stream", "audio/mpeg", "audio/webm/../x", "image/png"],
)
def test_wrong_content_type_is_415(ctype: str) -> None:
    assert code_of(webm_stub(), ctype) == "wrong_type"


@pytest.mark.parametrize(
    ("body", "ctype"),
    [
        (b"#!/bin/sh\nrm -rf ~\n" + b"\x00" * 64, "audio/webm"),
        (b"MZ" + b"\x00" * 64, "audio/wav"),
        (b"<html><script>alert(1)</script></html>", "audio/ogg"),
        (ogg_stub(), "audio/webm"),  # declared type and magic bytes disagree
        (webm_stub(), "audio/wav"),
        (b"RIFF\x00\x00\x00\x00AVI " + b"\x00" * 32, "audio/wav"),
        (b"\x00\x01", "audio/webm"),
    ],
)
def test_magic_bytes_must_match_the_declared_type(body: bytes, ctype: str) -> None:
    assert code_of(body, ctype) == "wrong_type"


def test_truncated_wav_header_is_wrong_type() -> None:
    assert code_of(wav_bytes(0.2)[:30], "audio/wav") == "wrong_type"


def test_wav_longer_than_120_seconds_is_413() -> None:
    long_wav = wav_bytes(121.0, rate=1000)
    with pytest.raises(AudioInvalid) as err:
        audio.validate_upload(long_wav, "audio/wav")
    assert (err.value.code, err.value.status) == ("too_long", 413)


def test_a_filename_style_content_type_is_never_trusted() -> None:
    # the parameters are ignored, only the media type counts: this one is a valid webm
    assert audio.validate_upload(webm_stub(), "audio/webm; filename=../../etc/passwd") == "webm"
