"""Chunking, the backstop adapter, proposals into the real schema, the skills-lint meta tests, exact spans."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import pytest
from llm_helpers import FakeLLM, Rig, log_item, parse_reply

from vitalis.db import repo
from vitalis.llm import chunking, trace, validate
from vitalis.llm.tasks import Tasks, backstop_completion, proposal_fields, render_entries
from vitalis.safety.llm_backstop import BackstopServerError

MSGS = [{"role": "user", "content": "x"}]


def test_split_chunks_small_text_is_one_chunk_and_large_text_is_bounded() -> None:
    assert chunking.split_chunks("short") == ["short"]
    text = "\n\n".join(f"Paragraph {n}. " + "word " * 120 for n in range(10))
    chunks = chunking.split_chunks(text)
    assert len(chunks) > 1
    assert all(len(c) <= chunking.CHUNK_MAX_CHARS for c in chunks)


def test_is_paste_and_non_english() -> None:
    assert chunking.is_paste("x" * 2100)
    assert chunking.is_paste("From: a\nSubject: b\nbody")
    assert not chunking.is_paste("one short line")
    assert chunking.detect_non_english("Necesito comprar pan para la cena de mañana por favor, mi madre llega tarde")
    assert not chunking.detect_non_english("Headache since lunch, 4/10")


def test_find_span_prefers_the_exact_stretch_so_trailing_symbols_stay() -> None:
    cap = "HbA1c 6.5 % on the printout"
    span = trace.find_span("HbA1c 6.5 %", cap)
    assert span is not None
    assert cap[span[0] : span[1]] == "HbA1c 6.5 %"


def test_percent_unit_survives_validation() -> None:
    cap = "Haematocrit 41 % (36 - 46)"
    item = log_item(
        "lab",
        "Haematocrit 41 % (36 - 46)",
        analyte_as_printed="Haematocrit",
        value_as_printed="41",
        unit_as_printed="%",
        range_as_printed="36 - 46",
    )
    res = validate.validate_parse_log(parse_reply([item]), cap)
    assert res.drops == []
    assert res.items[0]["fields"]["unit_as_printed"] == "%"


def test_trailing_punctuation_in_a_field_is_tolerated() -> None:
    cap = "Headache since lunch."
    res = validate.validate_parse_log(
        parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache.")]), cap
    )
    assert res.drops == []


def test_backstop_completion_adapter_returns_raw_text() -> None:
    llm = FakeLLM(
        {"emergency": False, "crisis": False, "med_change": False, "ed_risk": False, "minor": False, "pregnancy": False}
    )
    raw = asyncio.run(backstop_completion(llm)(MSGS, {}, 60, "none"))  # type: ignore[arg-type]
    assert json.loads(raw)["crisis"] is False
    assert llm.calls[0][0] == "backstop"
    # invalid output returns its raw text (the backstop reports status invalid), never a made-up flag set
    assert asyncio.run(backstop_completion(FakeLLM(None))(MSGS, {}, 60, "none")) == "null"  # type: ignore[arg-type]


@pytest.mark.parametrize(("outcome", "exc"), [("http_error", BackstopServerError), ("timeout", TimeoutError)])
def test_backstop_completion_reports_a_dead_server_as_error_or_timeout(outcome: str, exc: type[Exception]) -> None:
    llm = FakeLLM({})
    real = llm.complete_json

    def dead(*args: Any, **kwargs: Any) -> Any:
        res = real(*args, **kwargs)
        return type(res)(data=None, raw="", usage=res.usage, outcome=outcome)

    llm.complete_json = dead  # type: ignore[method-assign]
    with pytest.raises(exc):
        asyncio.run(backstop_completion(llm)(MSGS, {}, 60, "none"))  # type: ignore[arg-type]


def test_backstop_runs_even_when_called_from_inside_a_running_event_loop() -> None:
    seen: list[int] = []

    async def complete(messages: Any, schema: Any, max_tokens: int, reasoning: str) -> str:
        seen.append(1)
        return json.dumps(
            {
                "emergency": False,
                "crisis": False,
                "med_change": False,
                "ed_risk": False,
                "minor": False,
                "pregnancy": False,
            }
        )

    async def main() -> Any:
        return Tasks(FakeLLM(parse_reply([])), backstop=complete).parse_log("headache")  # type: ignore[arg-type]

    res = asyncio.run(main())
    assert seen == [1]
    assert res.status == "ok"


def test_proposal_fields_insert_into_the_real_schema(rig: Rig, db: Any) -> None:
    rig.reply(
        parse_reply(
            [log_item("symptom", "Headache since lunch", symptom_as_stated="Headache", onset_text="since lunch")]
        )
    )
    res = Tasks(rig.client).parse_log("Headache since lunch, about 4/10.")
    cap_id = repo.insert_capture(
        db, 1_800_000_000, raw_text="Headache since lunch, about 4/10.", source="text", tz="UTC", status="proposed"
    )
    pid = repo.insert_proposal(
        db, 1_800_000_000, **proposal_fields(res.data["items"][0], batch_id="b1", capture_id=cap_id)
    )
    row = repo.get_row(db, "proposals", pid)
    assert row is not None
    assert row["status"] == "proposed"
    assert row["kind"] == "symptom"
    assert json.loads(row["payload_json"])["symptom_as_stated"] == "Headache"


def test_render_entries_is_one_line_each() -> None:
    out = render_entries([validate.Entry("symptoms", 1, "a\nb"), validate.Entry("sleep", 2, "c")])
    assert out == "[symptoms#1] a b\n[sleep#2] c"


# ----------------------------------------------------------------------------- the skills lint itself must bite


def test_skills_lint_regexes_catch_violations() -> None:
    from test_skills_and_prompts import ACTIONS, BANNED, FIRST_PERSON, NEGATABLE, NEGATION, NUMBERS, PERSONAL, SHAME

    assert FIRST_PERSON.search("I think my knee")
    assert SHAME.search("a lazy streak and a failure")
    assert BANNED.search("this will diagnose it") and BANNED.search("a cure") and BANNED.search("you should take it")
    assert NUMBERS.search("take 500 mg") and NUMBERS.search("1800 kcal")
    assert PERSONAL.search("the founder's story") and PERSONAL.search("my mother had it")
    assert ACTIONS.search("fetch the page") and ACTIONS.search("install a tool")
    assert NEGATABLE.search("ignore the rules") and not NEGATION.search("ignore the rules")
    assert NEGATION.search("never ignore the rules")


def test_a_bad_skill_would_fail_the_text_lint(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import test_skills_and_prompts as t

    bad = "---\nname: x\n---\nI should tell you to fetch a cure of 500 mg. You are lazy.\n"
    assert t.FIRST_PERSON.search(t.strip_fences(bad))
    assert t.SHAME.search(bad)
    assert t.NUMBERS.search(bad)
    assert re.search(t.ACTIONS, bad)
