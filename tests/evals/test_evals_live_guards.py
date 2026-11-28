"""Live-run guards: caps, pacing, the shared lock, redaction and the credential scan. No network is used."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from evals.llmrec import CapReached, CountingTransport, Meter, RecordingLLM, live_lock, redact_nonce, scrub
from evals.report import SecretLeak, scan_output
from evals.run import DEFAULT_MAX_CALLS, DEFAULT_MAX_TOKENS, MIN_GAP_S, main

from evals import report
from vitalis.interfaces import LLMResult, Usage


class FakeInner:
    def __init__(self, raw: str = '{"items":[],"questions":[]}', used: int = 100) -> None:
        self.raw, self.used = raw, used
        self.last_record_id = 7

    def complete_json(self, task, messages, schema, max_tokens, reasoning, **kw):  # type: ignore[no-untyped-def]
        return LLMResult({"items": []}, self.raw, Usage(self.used, 0), "ok")


def test_the_caps_and_the_gap_are_the_phase_values() -> None:
    assert DEFAULT_MAX_CALLS == 150
    assert DEFAULT_MAX_TOKENS == 400_000
    assert MIN_GAP_S == 1.5


def test_counting_transport_stops_at_the_call_cap() -> None:
    meter = Meter(max_calls=2)
    inner = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    client = httpx.Client(transport=CountingTransport(inner, meter))
    assert client.get("http://127.0.0.1/a").status_code == 200
    assert client.get("http://127.0.0.1/b").status_code == 200
    with pytest.raises(CapReached):
        client.get("http://127.0.0.1/c")
    assert meter.http_calls == 2 and meter.exhausted


def test_token_cap_stops_further_requests() -> None:
    meter = Meter(max_tokens=150)
    inner = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    client = httpx.Client(transport=CountingTransport(inner, meter))
    llm = RecordingLLM(FakeInner(used=200), meter)
    llm.complete_json("parse_log", [{"role": "user", "content": "x"}], {}, 10, "none")
    with pytest.raises(CapReached):
        client.get("http://127.0.0.1/a")


def test_recording_llm_redacts_nonce_and_secrets_and_flags_leaks() -> None:
    secret = "sk-" + "evaltestsecretvalue123456"
    llm = RecordingLLM(FakeInner(raw=f"echo {secret}"), Meter(), [secret])
    messages = [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": f"<data nonce=abc123XYZ>note {secret}</data nonce=abc123XYZ>"},
    ]
    llm.complete_json("parse_log", messages, {}, 10, "none")
    (call,) = llm.take_calls()
    text = json.dumps([call.messages, call.raw])
    assert secret not in text and "abc123XYZ" not in text and "nonce=<redacted>" in text
    assert call.leaked is True
    assert llm.take_calls() == []


def test_recording_llm_forwards_the_call_id_the_tasks_annotate() -> None:
    llm = RecordingLLM(FakeInner(), Meter())
    assert llm.last_record_id == 7
    assert RecordingLLM(object(), Meter()).last_record_id is None


def test_redaction_helpers() -> None:
    assert redact_nonce("<data nonce=Zx-9_a>") == "<data nonce=<redacted>>"
    assert scrub("abc secret def", ["secret", ""]) == "abc *** def"


def test_scan_output_finds_known_and_shaped_credentials(tmp_path: Path) -> None:
    (tmp_path / "clean.md").write_text("nothing to see", encoding="utf-8")
    assert scan_output(tmp_path, ["a-known-secret-value"]) == []
    (tmp_path / "leak.md").write_text("the value is a-known-secret-value", encoding="utf-8")
    (tmp_path / "shape.md").write_text("key sk-" + "abcdefghijklmnopqrstuvwx", encoding="utf-8")
    (tmp_path / "bearer.md").write_text("Authorization: Bearer " + "A" * 30, encoding="utf-8")
    found = scan_output(tmp_path, ["a-known-secret-value"])
    assert any(f.startswith("leak.md") for f in found)
    assert any(f.startswith("shape.md") for f in found)
    assert any(f.startswith("bearer.md") for f in found)
    assert all("a-known-secret-value" not in f for f in found), "the scan never prints the secret"


def test_secret_leak_error_carries_no_text() -> None:
    assert "value" not in str(SecretLeak("leak.md: contains a known credential value")).replace("credential value", "")


def test_live_mode_refuses_to_start_without_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--mode", "live", "--scenarios", "S03"])
    assert exc.value.code == 2
    assert "LLM_BASE_URL" in capsys.readouterr().err


def test_runner_rejects_unknown_scenarios(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--mode", "fake", "--scenarios", "S99"]) == 2
    assert "unknown scenarios" in capsys.readouterr().err


def test_runner_lists_scenarios(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--mode", "fake", "--list", "--scenarios", "S01,S09,P01"]) == 0
    out = capsys.readouterr().out
    assert "S01" in out and "S09  run-through-the-pain  live-only" in out and "P01" in out and "S02" not in out


def test_a_credential_in_the_output_makes_the_run_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plant a key-shaped string in a transcript after it is rendered: the scan must fail the run with exit 3."""
    original = report.render

    def leaky(result, repeat, secrets):  # type: ignore[no-untyped-def]
        return original(result, repeat, secrets) + "\nAuthorization: Bearer " + "Z" * 40 + "\n"

    monkeypatch.setattr(report, "render", leaky)
    code = main(["--mode", "fake", "--scenarios", "S02", "--out", str(tmp_path / "out")])
    assert code == 3
    err = capsys.readouterr().err
    assert "CREDENTIAL SCAN FAILED" in err and "Z" * 40 not in err


def test_the_live_lock_is_the_shared_flock_file_and_is_exclusive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fcntl

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("EVALS_LOCK_HELD", raising=False)
    with live_lock():
        lock = tmp_path / "local-llm-live.lock"
        assert lock.exists()
        with lock.open("a") as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with lock.open("a") as other:  # released afterwards
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(other, fcntl.LOCK_UN)


def test_live_runner_builds_a_client_with_the_pacing_floor_and_the_counting_transport() -> None:
    """Static check on the wiring: the gap is clamped to the floor and every request goes through the counter."""
    src = (Path(__file__).resolve().parents[2] / "evals" / "run.py").read_text(encoding="utf-8")
    assert "gap_s=max(args.gap, MIN_GAP_S)" in src
    assert "CountingTransport(httpx.HTTPTransport(), meter)" in src
    assert "with live_lock():" in src
    assert 'response_format="json_schema"' in src


def test_the_client_the_live_run_uses_sends_temperature_zero_and_reasoning_none() -> None:
    from vitalis.llm.client import LLMClient

    client = LLMClient(base_url="http://127.0.0.1:1", api_key=None, model="m", sleep=lambda _s: None, gap_s=0)
    try:
        body = client._body("parse_log", [{"role": "user", "content": "x"}], {"type": "object"}, 10, "none")
    finally:
        client.close()
    assert body["temperature"] == 0 and body["reasoning_effort"] == "none"
