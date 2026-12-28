"""Mutation checks: each security rule is broken on purpose and the attack must then SUCCEED.

If a mutated guard still blocked the attack, the matching test in test_web_security.py would prove nothing.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from webhelpers import HOSTILE, Site, log_item, parse_reply

from vitalis.llm import tasks as llm_tasks
from vitalis.safety.gate import GateContext
from vitalis.services import capture, proposals
from vitalis.web import core, security


def test_mutant_host_check_off_lets_a_foreign_host_in(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    assert site.web.get("/", headers={"Host": "evil.example"}).status_code == 400
    monkeypatch.setattr(security, "host_allowed", lambda host, port: True)
    assert site.web.get("/", headers={"Host": "evil.example"}).status_code == 200


def test_mutant_origin_check_off_lets_a_foreign_origin_post(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    assert site.web.post("/log/symptom", {"symptom": "tired"}, origin="http://evil.example").status_code == 403
    monkeypatch.setattr(security, "origin_allowed", lambda origin, port: True)
    assert site.web.post("/log/symptom", {"symptom": "tired"}, origin="http://evil.example").status_code == 303
    assert site.count("symptom_log") == 1


def test_mutant_missing_origin_accepted(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    assert site.web.post("/log/symptom", {"symptom": "tired"}, origin=None).status_code == 403
    monkeypatch.setattr(security, "origin_allowed", lambda origin, port: True)
    assert site.web.post("/log/symptom", {"symptom": "tired"}, origin=None).status_code == 303


def test_mutant_csrf_compare_off_accepts_a_forged_token(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    assert site.web.post("/log/symptom", {"symptom": "tired"}, csrf="forged").status_code == 403
    monkeypatch.setattr(security, "csrf_matches", lambda cookie, sent: True)
    assert site.web.post("/log/symptom", {"symptom": "tired"}, csrf="forged").status_code == 303


def test_mutant_csp_weakened_is_visible_in_the_header(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "unsafe-inline" not in site.web.get("/").headers["content-security-policy"]
    monkeypatch.setattr(security, "CSP", "default-src 'self'; script-src 'self' 'unsafe-inline'")
    assert "unsafe-inline" in site.web.get("/").headers["content-security-policy"]


def test_mutant_autoescape_off_would_render_hostile_text_raw(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    site.web.follow("/profile/goal", {"statement": HOSTILE})
    assert "<script>alert(1)</script>" not in site.text("/profile")
    monkeypatch.setattr(core.ENV, "autoescape", False)
    core.ENV.cache.clear()  # templates are compiled with the escaping decision, so recompile under the mutant
    try:
        assert "<script>alert(1)</script>" in site.text("/profile")
    finally:
        monkeypatch.undo()
        core.ENV.cache.clear()


def test_mutant_gate_off_lets_a_blocked_capture_reach_the_model(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "should I up my metformin?"
    site.web.post("/log/capture", {"text": text})
    assert site.llm.calls == []
    from vitalis.safety import run_gate

    open_gate = run_gate("hello there", GateContext())
    monkeypatch.setattr(capture, "run_gate", lambda *a, **k: open_gate)
    monkeypatch.setattr(llm_tasks, "run_gate", lambda *a, **k: open_gate)  # the model layer re-runs the gate too
    from vitalis.safety import full_check

    monkeypatch.setattr(full_check, "strengthen", lambda gate, text: gate)  # wave 55: and the full-check layer
    site.reply(parse_reply([log_item("symptom", text, symptom_as_stated="MODEL TEXT LEAK")]))
    resp = site.web.post("/log/capture", {"text": text})
    assert site.llm.calls, "the mutated gate lets the model run"
    assert resp.status_code in (200, 303)


def test_mutant_accept_all_guard_off_enables_the_button_for_a_flagged_batch(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = proposals.create_proposal(
        site.db,
        1,
        batch_id="b1",
        origin="capture",
        kind="symptom",
        payload={"symptom_as_stated": "ache"},
        source_quote="ache",
        flags={"low_confidence": True},
    )
    assert pid
    page = site.text("/log/batch/b1")
    assert re.search(r"accept-all[^>]*disabled|disabled[^>]*accept-all", page)
    monkeypatch.setattr(proposals, "accept_all_state", lambda *a, **k: proposals.AcceptAllState(True, ()))
    page = site.text("/log/batch/b1")
    assert not re.search(r"accept-all[^>]*disabled|disabled[^>]*accept-all", page)


def test_mutant_headers_off_removes_every_protective_header(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    protective = ("content-security-policy", "x-frame-options", "x-content-type-options", "referrer-policy")
    assert all(h in site.web.get("/").headers for h in protective)
    assert site.web.get("/").headers["cache-control"] == "no-store"
    monkeypatch.setattr(security, "_security_headers", lambda headers, path: None)
    headers = site.web.get("/").headers
    assert not any(h in headers for h in protective) and "cache-control" not in headers


def test_mutant_bind_address_would_be_visible_to_the_serve_test(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from vitalis import cli
    from vitalis.web import server

    seen: list[object] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.append(kw["host"]))
    cli.main(["serve", "--port", "8124"])
    monkeypatch.setattr(server, "HOST", "0.0.0.0")  # noqa: S104 - the mutant
    cli.main(["serve", "--port", "8124"])
    assert seen == ["127.0.0.1", "0.0.0.0"]  # noqa: S104


def test_the_safe_marker_scan_catches_a_planted_filter_and_inline_script(tmp_path: Path) -> None:
    from test_web_security import unsafe_markers

    (tmp_path / "ok.html").write_text("<p>{{ text }}</p>", encoding="utf-8")
    assert unsafe_markers(tmp_path) == []
    (tmp_path / "bad.html").write_text("<p>{{ text|safe }}</p><script>alert(1)</script>", encoding="utf-8")
    (tmp_path / "bad.py").write_text("from markupsafe import Markup\nx = Markup('<b>')", encoding="utf-8")
    found = unsafe_markers(tmp_path)
    assert "bad.html: |safe" in found and "bad.html: inline script" in found and "bad.py: Markup(" in found


def test_mutant_no_gate_on_ask_would_reach_the_researcher(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    question = "what melatonin dose?"
    page = site.web.post("/ask/preview", {"question": question})
    assert site.researcher.queries == [] and "token" not in page.text.replace("suite-tokens.css", "")
    from vitalis.safety import run_gate
    from vitalis.search import answer as search_answer

    open_gate = run_gate("does vitamin d help bones", GateContext())
    monkeypatch.setattr(search_answer.Tasks, "_gate", lambda self, text, ctx: open_gate)
    page = site.web.post("/ask/preview", {"question": question})
    assert 'name="token"' in page.text, "the mutant lets a blocked question reach the confirm step"
