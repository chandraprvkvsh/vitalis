"""The /voice routes: upload validation over HTTP, security rules unchanged, end to end with the fake engine."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

import pytest
from voicehelpers import mp4_stub, ogg_stub, runtime_files, seg, wav_bytes, webm_stub
from webhelpers import ORIGIN, PAGES, Site, log_item, parse_reply, visible_text

from vitalis import paths
from vitalis.voice import audio
from vitalis.voice import service as service_mod
from vitalis.voice.stt import FakeTranscriber
from vitalis.web import security

WEB_SRC = Path(__file__).resolve().parents[2] / "src" / "vitalis" / "web"


def install(site: Site, **kw: Any) -> FakeTranscriber:
    fake = FakeTranscriber(**kw)
    site.app.state.voice_transcriber = fake
    return fake


def upload(
    site: Site,
    body: bytes = b"",
    ctype: str = "audio/webm",
    *,
    token: str | bool = True,
    origin: str | None = ORIGIN,
    extra: dict[str, str] | None = None,
    path: str = "/voice",
) -> Any:
    headers = dict(extra or {})
    if ctype:
        headers["Content-Type"] = ctype
    if token is True:
        headers["X-CSRF-Token"] = site.web.token
    elif isinstance(token, str):
        site.web.token  # noqa: B018 - make sure a cookie exists
        headers["X-CSRF-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    return site.web.request("POST", path, content=body, headers=headers)


def good(site: Site, text: str = "my knee aches after the stairs", **kw: Any) -> dict[str, Any]:
    install(site, text=text)
    resp = upload(site, webm_stub(), "audio/webm", **kw)
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def no_state_written(site: Site) -> None:
    for table in ("captures", "proposals", "symptom_log"):
        assert site.count(table) == 0, table


# ------------------------------------------------------------------ validation over HTTP


def test_good_upload_returns_the_transcript_for_editing_and_nothing_is_stored(site: Site) -> None:
    data = good(site)
    assert data["status"] == "ok" and data["text"] == "my knee aches after the stairs"
    no_state_written(site)
    assert runtime_files() == []
    assert site.llm.calls == [] and site.backstop.calls == 0, "no model call before the person reviews the words"


@pytest.mark.parametrize("body", [webm_stub(), ogg_stub(), mp4_stub(), wav_bytes(0.3)])
def test_all_accepted_containers(site: Site, body: bytes) -> None:
    kinds = {webm_stub(): "audio/webm", ogg_stub(): "audio/ogg", mp4_stub(): "audio/mp4", wav_bytes(0.3): "audio/wav"}
    install(site, text="hello there")
    assert upload(site, body, kinds[body]).status_code == 200


def test_empty_body_is_400(site: Site) -> None:
    install(site, text="x")
    resp = upload(site, b"")
    assert resp.status_code == 400 and resp.json()["code"] == "empty"


def test_oversize_by_content_length_and_by_stream(site: Site) -> None:
    fake = install(site, text="x")
    big = b"\x1a\x45\xdf\xa3" + b"\x00" * audio.MAX_BYTES
    resp = upload(site, big)
    assert resp.status_code == 413
    assert fake.calls == 0 and runtime_files() == []

    sent: list[int] = []

    async def chunks() -> Any:
        yield b"\x1a\x45\xdf\xa3"
        for i in range(40):
            sent.append(i)
            yield b"\x00" * (1024 * 1024)

    resp = site.web.request(
        "POST",
        "/voice",
        content=chunks(),
        headers={"Content-Type": "audio/webm", "X-CSRF-Token": site.web.token, "Origin": ORIGIN},
    )
    assert resp.status_code == 413
    assert fake.calls == 0
    assert len(sent) < 40, "the server stopped reading once the cap was passed"


@pytest.mark.parametrize("ctype", ["", "text/html", "application/json", "application/x-www-form-urlencoded"])
def test_wrong_content_type_is_refused_before_the_engine(site: Site, ctype: str) -> None:
    fake = install(site, text="x")
    resp = upload(site, webm_stub(), ctype)
    assert resp.status_code in (400, 415, 403)
    assert fake.calls == 0


def test_bytes_that_are_not_audio_are_415(site: Site) -> None:
    fake = install(site, text="x")
    resp = upload(site, b"#!/bin/sh\nrm -rf ~\n" + b"\x00" * 100, "audio/webm")
    assert resp.status_code == 415
    assert fake.calls == 0 and runtime_files() == []


def test_path_tricks_are_ignored(site: Site, tmp_path: Path) -> None:
    fake = install(site, text="fine")
    seen: list[Path] = []
    fake.on_call = seen.append
    resp = upload(
        site,
        webm_stub(),
        "audio/webm",
        path="/voice?name=../../evil&filename=/etc/passwd",
        extra={"X-Filename": "../../../../tmp/evil.webm", "Content-Disposition": 'attachment; filename="../../x"'},
    )
    assert resp.status_code == 200
    assert seen and seen[0].parent == paths.runtime_dir()
    assert not (tmp_path / "evil").exists() and not Path("/tmp/evil.webm").exists()
    assert runtime_files() == []


def test_too_long_audio_is_413(site: Site) -> None:
    install(site, text="x", duration_s=900.0)
    resp = upload(site, webm_stub(), "audio/webm")
    assert resp.status_code == 413 and resp.json()["code"] == "too_long"
    assert runtime_files() == []


def test_engine_failure_is_a_clear_error_the_temp_file_is_gone_and_no_words_leak(site: Site) -> None:
    install(site, error=RuntimeError("secret words in the exception"))
    resp = upload(site, webm_stub(), "audio/webm")
    assert resp.status_code == 500 and resp.json()["status"] == "error"
    assert "secret words" not in resp.text
    assert runtime_files() == []


def test_model_missing_is_503_with_setup_copy(site: Site, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("VITALIS_VOICE_MODEL_DIR", str(tmp_path / "no-model-here"))
    resp = upload(site, webm_stub(), "audio/webm")
    assert resp.status_code == 503 and "one-time setup" in resp.json()["message"]
    status = site.web.get("/voice/status").json()
    assert status["available"] is False and "one-time setup" in status["message"]
    assert runtime_files() == []


def test_status_with_a_fake_engine(site: Site) -> None:
    install(site, text="x")
    st = site.web.get("/voice/status").json()
    assert st["available"] is True and st["max_seconds"] == 120 and st["max_bytes"] == audio.MAX_BYTES


def test_one_recording_at_a_time_is_429(site: Site) -> None:
    gate, started = threading.Event(), threading.Event()
    install(site, text="x", on_call=lambda _p: (started.set(), gate.wait(5)))
    service = service_mod.service_for(site.app)
    t = threading.Thread(target=lambda: service.transcribe(webm_stub(), "audio/webm"))
    t.start()
    assert started.wait(5)
    resp = upload(site, webm_stub(), "audio/webm")
    gate.set()
    t.join(5)
    assert resp.status_code == 429 and "one at a time" in resp.json()["message"].lower()


def test_timeout_is_504(site: Site) -> None:
    gate = threading.Event()
    install(site, text="x", on_call=lambda _p: gate.wait(5))
    service_mod.service_for(site.app).timeout_s = 0.2
    resp = upload(site, webm_stub(), "audio/webm")
    gate.set()
    assert resp.status_code == 504 and "took too long" in resp.json()["message"].lower()


def test_silence_says_nothing_was_saved(site: Site) -> None:
    install(site, segments=[seg("Thanks for watching!")])
    data = upload(site, webm_stub(), "audio/webm").json()
    assert data == {"status": "empty", "message": "Didn't catch anything; nothing was saved."}
    no_state_written(site)


# ------------------------------------------------------------------ CSRF, Origin, Host, CSP


def test_upload_needs_the_csrf_token(site: Site) -> None:
    fake = install(site, text="x")
    assert upload(site, webm_stub(), token=False).status_code == 403
    assert upload(site, webm_stub(), token="wrong").status_code == 403
    assert fake.calls == 0 and runtime_files() == []


@pytest.mark.parametrize("origin", ["http://evil.example", "https://127.0.0.1:8765", "null", "", None])
def test_upload_checks_origin(site: Site, origin: str | None) -> None:
    fake = install(site, text="x")
    assert upload(site, webm_stub(), origin=origin).status_code == 403
    assert fake.calls == 0


def test_upload_bad_host_is_refused(site: Site) -> None:
    fake = install(site, text="x")
    assert upload(site, webm_stub(), extra={"Host": "evil.example"}).status_code == 400
    assert fake.calls == 0


def test_every_voice_post_route_needs_the_csrf_token(site: Site) -> None:
    for path in ("/voice", "/voice/chips", "/voice/capture"):
        assert site.web.post(path, {}, csrf=False).status_code == 403, path
        assert site.web.post(path, {}, csrf="nope").status_code == 403, path


def test_the_voice_post_routes_exist_so_the_security_sweeps_cover_them(site: Site) -> None:
    from test_web_security import post_paths

    assert {"/voice", "/voice/chips", "/voice/capture"} <= set(post_paths(site))


def test_csp_is_unchanged_on_the_log_page_and_the_voice_routes(site: Site) -> None:
    for path in ("/log", "/voice/status", "/static/voice.js"):
        csp = site.web.get(path).headers["content-security-policy"]
        assert csp == security.CSP, path
        assert "unsafe-inline" not in csp and "media-src" not in csp
    assert "microphone" not in security.CSP


def test_voice_get_route_has_the_security_headers_and_no_cors(site: Site) -> None:
    resp = site.web.get("/voice/status")
    assert resp.headers["cache-control"] == "no-store" and resp.headers["x-content-type-options"] == "nosniff"
    assert not any(k.lower().startswith("access-control-") for k in resp.headers)
    assert resp.headers["content-type"].startswith("application/json")


def test_log_page_has_the_voice_panel_without_inline_script_or_handlers(site: Site) -> None:
    body = site.text("/log")
    assert 'id="voice-panel"' in body and 'id="voice-button"' in body and 'aria-live="polite"' in body
    assert '<script src="/static/voice.js"' in body
    assert not re.search(r"<script(?![^>]*\bsrc=)", body)
    assert not re.search(r"\son[a-z]+\s*=", body) and not re.search(r"\sstyle\s*=", body)
    text = visible_text(body).lower()
    assert "never leaves this computer" in text and "never saved" in text
    assert site.web.get("/static/voice.js").status_code == 200
    assert site.web.get("/static/voice.css").status_code == 200


def test_other_pages_do_not_load_the_voice_script(site: Site) -> None:
    for path in PAGES:
        if path != "/log":
            assert "voice.js" not in site.text(path), path


def test_voice_js_is_local_only_and_never_submits_by_itself(site: Site) -> None:
    js = site.web.get("/static/voice.js").text
    assert "localhost" in js and "127.0.0.1" in js and "getUserMedia" in js and "MediaRecorder" in js
    assert "requestSubmit" not in js and ".submit(" not in js
    assert "X-CSRF-Token" in js and "textContent" in js
    for bad in ("innerHTML", "eval(", "document.write", "outerHTML", "insertAdjacentHTML", "XMLHttpRequest"):
        assert bad not in js, bad
    assert not re.search(r"https?://", js)
    assert "60000" in js, "a recording ends by itself after 60 seconds"


def test_voice_css_loads_nothing_from_the_network() -> None:
    css = (WEB_SRC / "static" / "voice.css").read_text(encoding="utf-8")
    assert not re.search(r"(?i)@import|url\(|https?://", css)


# ------------------------------------------------------------------ chips in the response


def test_response_carries_chips_for_doses_hedges_and_low_confidence(site: Site) -> None:
    install(site, segments=[seg("maybe I took 15 mg at 8 am"), seg("then my ALT", start=3, end=5, logprob=-1.2)])
    data = upload(site, webm_stub(), "audio/webm").json()
    kinds = {c["kind"] for c in data["chips"]}
    assert {"hedge", "dose", "time", "unsure"} <= kinds
    for chip in data["chips"]:
        assert set(chip) >= {"kind", "text", "question", "needs_confirm", "key"}
    dose = next(c for c in data["chips"] if c["kind"] == "dose")
    assert dose["needs_confirm"] is True and dose["key"] == "dose:15 mg"


def test_chips_endpoint_follows_the_edited_text(site: Site) -> None:
    resp = site.web.post("/voice/chips", {"text": "took 50 mg"})
    assert resp.status_code == 200
    body = resp.json()
    assert [c["key"] for c in body["chips"]] == ["dose:50 mg"] and body["required"] == ["dose:50 mg"]
    assert site.count("captures") == 0 and site.llm.calls == []


def test_chips_endpoint_refuses_oversized_text(site: Site) -> None:
    resp = site.web.post("/voice/chips", {"text": "x" * 25_000})
    assert resp.status_code in (400, 413)


def test_response_text_is_plain_data(site: Site) -> None:
    evil = "<script>alert(1)</script> & my knee aches"
    install(site, text=evil)
    resp = upload(site, webm_stub(), "audio/webm")
    assert resp.headers["content-type"].startswith("application/json") and resp.json()["text"] == evil


# ------------------------------------------------------------------ transcript first, then the typed path


def test_end_to_end_voice_to_editable_text_to_proposals(site: Site) -> None:
    data = good(site, "my knee aches after the stairs, um")
    assert site.count("captures") == 0
    edited = data["text"].replace(", um", "")
    site.reply(parse_reply([log_item("symptom", "my knee aches after the stairs", symptom_as_stated="Knee ache")]))
    resp = site.web.post("/voice/capture", {"text": edited})
    assert resp.status_code == 303, resp.text[:300]
    page = site.web.get(resp.headers["location"]).text
    assert "Knee ache" in page
    row = site.rows("captures")[0]
    assert row["source"] == "voice" and row["raw_text"] == edited
    assert site.count("proposals") == 1 and site.count("symptom_log") == 0, "proposals only, nothing recorded yet"
    assert len(site.llm.calls) == 1 and runtime_files() == []


def test_doses_heard_need_a_tick_before_anything_is_parsed(site: Site) -> None:
    data = good(site, "my knee aches and I took 15 mg at 8 am")
    required = {c["key"] for c in data["chips"] if c["needs_confirm"]}
    assert required == {"dose:15 mg", "time:8 am"}
    site.reply(parse_reply([log_item("symptom", "my knee aches", symptom_as_stated="Knee ache")]))
    refused = site.web.post("/voice/capture", {"text": data["text"]})
    assert refused.status_code == 303 and "/log/batch/" not in refused.headers["location"]
    assert site.count("captures") == 0 and site.llm.calls == [], "nothing stored and no model call without the ticks"
    half = site.web.post("/voice/capture", {"text": data["text"], "ack": ["dose:15 mg"]})
    assert "/log/batch/" not in half.headers["location"] and site.llm.calls == []
    ok = site.web.post("/voice/capture", {"text": data["text"], "ack": sorted(required)})
    assert ok.status_code == 303 and "/log/batch/" in ok.headers["location"] and len(site.llm.calls) == 1
    assert site.rows("captures")[0]["source"] == "voice"


def test_editing_a_number_after_the_ticks_needs_a_new_tick(site: Site) -> None:
    resp = site.web.post("/voice/capture", {"text": "I took 50 mg", "ack": ["dose:15 mg"]})
    assert "/log/batch/" not in resp.headers["location"] and site.count("captures") == 0 and site.llm.calls == []


def test_text_without_numbers_needs_no_tick(site: Site) -> None:
    site.reply(parse_reply([log_item("symptom", "my knee aches", symptom_as_stated="Knee ache")]))
    resp = site.web.post("/voice/capture", {"text": "my knee aches"})
    assert "/log/batch/" in resp.headers["location"]


def test_the_voice_capture_route_cannot_be_used_to_claim_another_source(site: Site) -> None:
    site.reply(parse_reply([log_item("symptom", "my knee aches", symptom_as_stated="Knee ache")]))
    site.web.post("/voice/capture", {"text": "my knee aches", "source": "import"})
    assert site.rows("captures")[0]["source"] == "voice"


def test_empty_or_oversize_voice_capture_is_refused_with_a_note(site: Site) -> None:
    assert site.web.post("/voice/capture", {"text": "   "}).status_code == 303
    assert site.web.post("/voice/capture", {"text": "a" * 20_001}).status_code in (303, 413)
    assert site.count("captures") == 0 and site.llm.calls == []


def test_no_audio_or_transcript_blob_is_stored_in_the_database(site: Site) -> None:
    good(site)
    marker = b"\x1a\x45\xdf\xa3"
    for table in ("captures", "proposals", "audit_log", "llm_calls"):
        for r in site.db.execute(f"SELECT * FROM {table}"):  # noqa: S608
            assert not any(isinstance(v, bytes) and marker in v for v in tuple(r))


def test_voice_panel_copy_avoids_the_banned_words(site: Site) -> None:
    from test_web_copy import hits

    assert hits(visible_text(site.text("/log"))) == []
