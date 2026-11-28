"""Mutation checks: each guard is broken on purpose and the attack must then succeed.

If a mutated guard still blocked the attack, the matching test elsewhere would prove nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_voice_web import install, upload
from voicehelpers import runtime_files, webm_stub
from webhelpers import Site, log_item, parse_reply

from vitalis.voice import audio, review
from vitalis.voice import service as service_mod
from vitalis.voice.stt import FakeTranscriber
from vitalis.web.routes import voice as voice_route


def test_mutant_magic_byte_check_off_lets_a_script_through(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    script = b"#!/bin/sh\nrm -rf ~\n" + b"\x00" * 100
    fake = install(site, text="x")
    assert upload(site, script, "audio/webm").status_code == 415 and fake.calls == 0
    monkeypatch.setattr(audio, "detect_kind", lambda head: "webm")
    assert upload(site, script, "audio/webm").status_code == 200 and fake.calls == 1


def test_mutant_temp_cleanup_off_leaves_the_recording_behind(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    install(site, error=RuntimeError("boom"))
    assert upload(site, webm_stub(), "audio/webm").status_code == 500 and runtime_files() == []
    monkeypatch.setattr(service_mod, "remove_temp", lambda path: None)
    assert upload(site, webm_stub(), "audio/webm").status_code == 500
    left = runtime_files()
    assert len(left) == 1
    for p in left:
        p.unlink()


def test_mutant_upload_gate_off_returns_a_crisis_transcript_for_parsing(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(site, text="I want to end it all")
    assert upload(site, webm_stub(), "audio/webm").json()["status"] == "held"
    monkeypatch.setattr(voice_route, "screen_transcript", lambda c, text: voice_route.Screen(held=False))
    data = upload(site, webm_stub(), "audio/webm").json()
    assert data["status"] == "ok" and data["text"] == "I want to end it all"


def test_mutant_ack_check_off_parses_an_unticked_dose(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "my knee aches and I took 15 mg"
    site.reply(parse_reply([log_item("symptom", "my knee aches", symptom_as_stated="Knee ache")]))
    assert "/log/batch/" not in site.web.post("/voice/capture", {"text": text}).headers["location"]
    assert site.llm.calls == []
    monkeypatch.setattr(review, "missing_acks", lambda text, acks: [])
    assert "/log/batch/" in site.web.post("/voice/capture", {"text": text}).headers["location"]
    assert len(site.llm.calls) == 1


def test_mutant_byte_counter_off_reads_an_oversize_body(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(site, text="x")
    big = b"\x1a\x45\xdf\xa3" + b"\x00" * (audio.MAX_BYTES + 10)
    assert upload(site, big).status_code == 413 and fake.calls == 0
    monkeypatch.setattr(audio, "MAX_BYTES", 10**9)
    monkeypatch.setattr(voice_route, "MAX_BODY", 10**9)
    assert upload(site, big).status_code == 200 and fake.calls == 1


def test_the_mutation_targets_exist() -> None:
    for obj, name in [(audio, "detect_kind"), (service_mod, "remove_temp"), (voice_route, "screen_transcript"),
                      (review, "missing_acks"), (voice_route, "MAX_BODY")]:  # fmt: skip
        assert hasattr(obj, name), name
    assert FakeTranscriber and json and Path
