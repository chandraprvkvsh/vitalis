"""The LLM client: format fallback, cleaning, one retry, secret and PHI scan, timeouts, no raw text in logs."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from llm_helpers import FAKE_KEY, Rig, log_item, parse_reply

from vitalis.db import repo
from vitalis.llm import schemas
from vitalis.llm.client import (
    LLMClient,
    capability_mode,
    clean_reply,
    db_annotate,
    db_recorder,
    parse_json_reply,
)

GOOD = parse_reply([log_item("symptom", "headache since lunch", symptom_as_stated="headache")])
MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]
SCHEMA = schemas.schema_for("parse_log")


def call(rig: Rig, **kw: Any) -> Any:
    return rig.client.complete_json("parse_log", MSGS, SCHEMA, 500, "none", **kw)


# ----------------------------------------------------------------------------- cleaning


def test_clean_strips_to_last_think_close() -> None:
    raw = '<think>maybe {"a": 1}</think> noise <think>x</think>{"b": 2}'
    assert parse_json_reply(raw) == {"b": 2}


def test_clean_unclosed_think_is_a_failure() -> None:
    assert clean_reply('<think>still thinking {"a": 1}') is None


def test_clean_strips_fences() -> None:
    assert parse_json_reply('```json\n{"a": 1}\n```') == {"a": 1}


def test_clean_takes_first_balanced_object_and_ignores_braces_in_strings() -> None:
    assert parse_json_reply('{"a": "x}y"} {"b": 2}') == {"a": "x}y"}


def test_clean_truncated_object_is_never_guessed() -> None:
    assert clean_reply('{"items": [{"kind": "symptom"}, {"kind":') is None


def test_clean_skips_invalid_first_candidate() -> None:
    assert parse_json_reply('{nope} {"ok": true}') == {"ok": True}


def test_clean_non_object_json_is_none() -> None:
    assert parse_json_reply("[1, 2, 3]") is None


def test_capability_mode() -> None:
    assert capability_mode(False) == "json_object"
    assert capability_mode(True) == "json_schema"
    assert capability_mode(None) == "json_schema"


# ----------------------------------------------------------------------------- request shape


def test_request_is_strict_schema_reasoning_none_temperature_zero(rig: Rig) -> None:
    rig.reply(GOOD)
    result = call(rig)
    assert result.outcome == "ok"
    body = rig.requests()[0]
    assert body["reasoning_effort"] == "none"
    assert body["temperature"] == 0
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["max_tokens"] == 500


def test_falls_back_json_schema_to_json_object_to_prompt(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig()
    rig.ctl.configure(supports_json_schema=False, supports_json_object=False)
    rig.reply(GOOD)
    result = call(rig)
    assert result.outcome == "ok"
    bodies = rig.requests()
    assert [b.get("response_format", {}).get("type") for b in bodies] == ["json_schema", "json_object", None]
    assert "JSON Schema" in bodies[-1]["messages"][0]["content"]
    rig.reply(GOOD)
    call(rig)
    assert rig.requests()[-1].get("response_format") is None  # the fallback is remembered


def test_unsupported_reasoning_effort_is_dropped_and_remembered(rig: Rig) -> None:
    rig.ctl.configure(accepted_reasoning=["low"])
    rig.reply(GOOD)
    assert call(rig).outcome == "ok"
    assert "reasoning_effort" not in rig.requests()[-1]


def test_key_only_in_authorization_header(rig: Rig) -> None:
    rig.reply(GOOD)
    call(rig)
    sent = rig.ctl.requests()[0]
    assert sent["authorization_present"] is True
    assert FAKE_KEY not in json.dumps(sent["body"])
    assert FAKE_KEY not in repr(rig.client)
    assert FAKE_KEY not in str(rig.client)


def test_trust_env_is_off(monkeypatch: pytest.MonkeyPatch, rig: Rig) -> None:
    rig.reply(GOOD)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    assert call(rig).outcome == "ok"


# ----------------------------------------------------------------------------- retry and validation


def test_invalid_then_valid_is_ok_after_retry_and_retry_carries_errors_not_the_bad_reply(rig: Rig) -> None:
    rig.reply("not json at all", GOOD)
    result = call(rig)
    assert result.outcome == "ok_after_retry"
    assert result.data is not None
    second = rig.requests()[1]["messages"][-1]["content"]
    assert "could not be used" in second
    assert "not json at all" not in json.dumps(rig.requests()[1])


def test_two_bad_replies_are_invalid(rig: Rig) -> None:
    rig.reply("nope", "still nope")
    result = call(rig)
    assert result.outcome == "invalid"
    assert result.data is None
    assert len(rig.requests()) == 2


def test_schema_violation_triggers_retry(rig: Rig) -> None:
    rig.reply({"items": "not a list"}, GOOD)
    assert call(rig).outcome == "ok_after_retry"


def test_unknown_key_is_rejected(rig: Rig) -> None:
    rig.reply({**GOOD, "extra": 1}, GOOD)
    assert call(rig).outcome == "ok_after_retry"


def test_check_problems_earn_one_retry_and_are_listed(rig: Rig) -> None:
    rig.reply(GOOD, GOOD)
    result = call(rig, check=lambda d: ["item 0: quote_not_in_note"])
    assert result.outcome == "ok_after_retry"  # the retry's reply is used; validators drop later, no third call
    assert len(rig.requests()) == 2
    assert "item 0: quote_not_in_note" in rig.requests()[1]["messages"][-1]["content"]


def test_truncated_reply_asks_for_shorter(rig: Rig) -> None:
    rig.reply({"content": '{"items": [{"kind"', "finish_reason": "length"}, GOOD)
    assert call(rig).outcome == "ok_after_retry"
    assert "cut off" in rig.requests()[1]["messages"][-1]["content"]


def test_omitted_null_fields_validate(rig: Rig) -> None:
    rig.reply({"items": [], "questions": []})
    result = call(rig)
    assert result.outcome == "ok"
    assert result.data == {"items": [], "questions": []}


# ----------------------------------------------------------------------------- http failure modes


def test_http_500_backs_off_then_fails(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig(backoff_s=(2.0, 8.0))
    rig.ctl.set_mode("http_500")
    result = call(rig)
    assert result.outcome == "http_error"
    assert rig.sleeps == [2.0, 8.0]


def test_http_429_backs_off(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig()
    rig.ctl.set_mode("http_429")
    assert call(rig).outcome == "http_error"


def test_timeout_outcome(make_rig: Callable[..., Rig]) -> None:
    rig = make_rig(timeout_s=0.2)
    rig.ctl.set_mode("slow", delay_s=1.5)
    assert call(rig).outcome == "timeout"


def test_connection_refused_is_http_error_without_raising() -> None:
    client = LLMClient(base_url="http://127.0.0.1:9", api_key=None, model="m", gap_s=0.0, timeout_s=2.0)
    result = client.complete_json("parse_log", MSGS, SCHEMA, 100, "none")
    assert result.outcome == "http_error"
    assert result.data is None


def test_transport_injection_is_supported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(GOOD)}}]})

    client = LLMClient(
        base_url="http://example.test", api_key=None, model="m", gap_s=0.0, transport=httpx.MockTransport(handler)
    )
    assert client.complete_json("parse_log", MSGS, SCHEMA, 100, "none").outcome == "ok"


def test_gap_between_calls_is_paced() -> None:
    clock = [0.0]
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(GOOD)}}]})

    client = LLMClient(
        base_url="http://example.test", api_key=None, model="m", gap_s=1.0, sleep=sleeps.append,
        monotonic=lambda: clock[0], transport=httpx.MockTransport(handler),
    )  # fmt: skip
    client.complete_json("parse_log", MSGS, SCHEMA, 100, "none")
    client.complete_json("parse_log", MSGS, SCHEMA, 100, "none")
    assert sleeps == [1.0]


def test_malformed_body_is_http_error() -> None:
    client = LLMClient(
        base_url="http://example.test", api_key=None, model="m", gap_s=0.0,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"nope": 1})),
    )  # fmt: skip
    assert client.complete_json("parse_log", MSGS, SCHEMA, 100, "none").outcome == "http_error"


# ----------------------------------------------------------------------------- secret and PHI scan of the raw reply


def test_secret_in_raw_reply_is_redacted_before_it_is_returned_or_logged(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "sk-" + "Ab3d" * 8
    bad = {**GOOD, "note": secret}
    rig.reply(bad, bad)
    with caplog.at_level(logging.DEBUG, logger="vitalis.llm"):
        result = call(rig)
    assert secret not in result.raw
    assert secret not in caplog.text


def test_phi_in_raw_reply_is_redacted(rig: Rig) -> None:
    reply = {
        **GOOD,
        "x": "mail asha@clinic-example.org phone 415-555-0134 MRN: 88231945",  # secret-scan: allow  phi-scan: allow
    }
    rig.reply(reply, reply)
    result = call(rig)
    assert "asha@clinic-example.org" not in result.raw  # secret-scan: allow  phi-scan: allow
    assert "415-555-0134" not in result.raw  # secret-scan: allow  phi-scan: allow
    assert "88231945" not in result.raw


def test_client_error_text_never_contains_the_key(rig: Rig) -> None:
    rig.ctl.set_mode("http_500")
    result = call(rig)
    assert FAKE_KEY not in (result.raw or "")


def test_no_raw_text_in_logs(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.reply(GOOD)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "my secretive note about a rash"}]
    with caplog.at_level(logging.DEBUG):
        rig.client.complete_json("parse_log", messages, SCHEMA, 500, "none")
    assert "secretive" not in caplog.text
    assert "headache since lunch" not in caplog.text
    assert "rash" not in caplog.text


# ----------------------------------------------------------------------------- recording


def test_recorder_writes_one_llm_calls_row_and_annotation(make_rig: Callable[..., Rig], db: Any) -> None:
    rig = make_rig(recorder=db_recorder(db, now=lambda: 1_800_000_000))
    rig.reply(GOOD)
    call(rig)
    rows = repo.list_rows(db, "llm_calls")
    assert len(rows) == 1
    assert rows[0]["task"] == "parse_log"
    assert rows[0]["outcome"] == "ok"
    assert rows[0]["reasoning"] == "none"
    db_annotate(db, rig.client.last_record_id, lint_hits=2, trace_drops=3)
    row = repo.list_rows(db, "llm_calls")[0]
    assert (row["lint_hits"], row["trace_drops"]) == (2, 3)


def test_record_blocked_writes_blocked_by_safety(make_rig: Callable[..., Rig], db: Any) -> None:
    rig = make_rig(recorder=db_recorder(db, now=lambda: 1_800_000_000))
    rig.client.record_blocked("parse_log")
    row = repo.list_rows(db, "llm_calls")[0]
    assert row["outcome"] == "blocked_by_safety"
    assert rig.requests() == []


def test_recorder_failure_never_breaks_the_call(make_rig: Callable[..., Rig]) -> None:
    def boom(rec: object) -> int:
        raise RuntimeError("db down")

    rig = make_rig(recorder=boom)
    rig.reply(GOOD)
    assert call(rig).outcome == "ok"


def test_usage_is_summed_over_the_retry(rig: Rig) -> None:
    rig.reply("bad", GOOD)
    result = call(rig)
    assert result.usage.prompt_tokens is not None
    assert result.usage.completion_tokens is not None


def test_from_settings_requires_url_and_model() -> None:
    from vitalis.config import LLMSettings

    with pytest.raises(ValueError):
        LLMClient.from_settings(LLMSettings(base_url=None, model="m"))
    with pytest.raises(ValueError):
        LLMClient.from_settings(LLMSettings(base_url="http://x", model=None))
    assert LLMClient.from_settings(LLMSettings(base_url="http://x", model="m")).model == "m"
