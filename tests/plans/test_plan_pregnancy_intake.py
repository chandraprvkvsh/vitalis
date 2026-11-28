"""Pregnancy intake field: explicit answer, ask-first card when it is unknown, free text overrides a 'none' answer.

Written before the code. The canonical intake values are pregnant, breastfeeding, planning, none, prefer_not and
unknown. Stored legacy values map as: not_set -> unknown, prefer_not -> declined, not_pregnant -> none_stated,
trying -> planning, postpartum stays a pregnancy-gate value.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from gate_helpers import AREAS, acts, gate_ids, mk, run

from vitalis.clock import FakeClock
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo
from vitalis.plans import context as cx
from vitalis.plans import gates

ASK = "card.pregnancy_ask"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


CLOCK = FakeClock(NOW)


# --------------------------------------------------------------------------- the ask-first rule


def test_unknown_intake_asks_first_in_nutrition_and_activity_only() -> None:
    r = run(preg="unknown")
    assert acts(r) == {"nutrition": "ALLOW_WITH_CARD", "activity": "ALLOW_WITH_CARD", "sleep": "ALLOW",
                       "daily_actions": "ALLOW_WITH_CARD"}  # fmt: skip
    for area in ("nutrition", "activity"):
        assert ASK in r.areas[area].card_ids
        assert "gate.pregnancy_ask" in r.areas[area].gate_ids
    assert ASK not in r.areas["sleep"].card_ids
    assert ASK in r.areas["daily_actions"].card_ids
    assert "pregnancy_status" in r.unknowns


def test_the_ask_does_not_stop_progression_or_mark_clinician_first() -> None:
    r = run(preg="unknown")
    assert r.areas["activity"].progression_allowed
    assert not r.areas["activity"].clinician_first and not r.areas["nutrition"].clinician_first


@pytest.mark.parametrize(
    "answer", ["none", "prefer_not", "pregnant", "breastfeeding", "planning", "trying", "postpartum"]
)
def test_an_answered_intake_does_not_ask_again(answer: str) -> None:
    r = run(preg=answer)
    assert ASK not in {c for a in AREAS for c in r.areas[a].card_ids}


def test_none_answer_is_a_plain_allow() -> None:
    assert acts(run(preg="none")) == {
        "nutrition": "ALLOW",
        "activity": "ALLOW",
        "sleep": "ALLOW",
        "daily_actions": "ALLOW",
    }


def test_declined_is_not_unknown_and_adds_no_card() -> None:
    r = run(preg="prefer_not")
    assert acts(r)["nutrition"] == "ALLOW" and "pregnancy_status" not in r.unknowns


@pytest.mark.parametrize("answer", ["pregnant", "breastfeeding", "planning", "trying", "postpartum"])
def test_pregnancy_like_answers_use_the_pregnancy_gate(answer: str) -> None:
    r = run(preg=answer)
    assert "gate.pregnancy" in gate_ids(r)
    assert r.areas["nutrition"].clinician_first and r.areas["activity"].clinician_first
    assert not r.areas["activity"].progression_allowed


def test_unrecognised_stored_value_counts_as_unknown_not_as_an_answer() -> None:
    r = run(preg="banana")
    assert ASK in r.areas["nutrition"].card_ids


def test_a_provided_unknown_value_is_unknown() -> None:
    c = replace(mk(), pregnancy_status=cx.Known.provided("unknown"))
    assert ASK in gates.evaluate_gates(c).areas["activity"].card_ids


def test_male_adult_is_not_asked() -> None:
    assert acts(run(preg="unknown", sex="male"))["nutrition"] == "ALLOW"


@pytest.mark.parametrize("sex", ["female", "intersex", "other", "prefer_not"])
def test_female_or_unspecified_adult_is_asked(sex: str) -> None:
    c = mk(preg="unknown", sex=sex) if sex != "prefer_not" else replace(mk(preg="unknown"), sex=cx.Known.declined())
    assert ASK in gates.evaluate_gates(c).areas["nutrition"].card_ids


def test_unknown_sex_is_unspecified() -> None:
    assert cx.PlanContext.empty().sex.state == "unknown"
    assert ASK in run(preg="unknown").areas["nutrition"].card_ids


def test_unconfirmed_adult_and_minor_are_blocked_without_the_ask_card() -> None:
    for spec in ({"adult": None}, {"adult": False}, {"minor": True}):
        r = run(preg="unknown", **spec)
        assert acts(r)["nutrition"] == "BLOCK", spec
        assert ASK not in r.areas["nutrition"].card_ids, spec


def test_ed_still_blocks_nutrition_and_the_ask_still_shows_on_activity() -> None:
    r = run(preg="unknown", ed=True)
    assert acts(r)["nutrition"] == "BLOCK" and ASK in r.areas["activity"].card_ids


def test_ask_is_added_beside_other_gates_and_never_relaxes_them() -> None:
    base = run(preg="none", cond=["atrial fibrillation"])
    asked = run(preg="unknown", cond=["atrial fibrillation"])
    for area in AREAS:
        assert set(base.areas[area].card_ids) <= set(asked.areas[area].card_ids)
        assert asked.areas[area].clinician_first == base.areas[area].clinician_first
    assert ASK in asked.areas["nutrition"].card_ids


def test_a_pregnancy_signal_replaces_the_ask() -> None:
    r = run(preg="unknown", free=["due in March"])
    assert "gate.pregnancy" in gate_ids(r) and ASK not in r.areas["nutrition"].card_ids


# --------------------------------------------------------------------------- free text overrides a 'none' answer


@pytest.mark.parametrize(
    "text", ["due in March", "8 months gone", "breast feeding my baby", "we are expecting", "I am pregnant"]
)
def test_free_text_pregnancy_overrides_a_none_answer(text: str) -> None:
    r = run(preg="none", free=[text])
    assert "gate.pregnancy" in gate_ids(r), text
    assert r.areas["nutrition"].clinician_first and r.areas["activity"].clinician_first


def test_free_text_pregnancy_overrides_a_declined_answer() -> None:
    assert "gate.pregnancy" in gate_ids(run(preg="prefer_not", free=["28 weeks pregnant"]))


def test_negated_free_text_does_not_override_and_a_stored_answer_is_never_relaxed_by_text() -> None:
    assert "gate.pregnancy" not in gate_ids(run(preg="none", free=["I am not pregnant"]))
    assert "gate.pregnancy" in gate_ids(run(preg="pregnant", free=["I am not pregnant"]))


# --------------------------------------------------------------------------- the gate data carries the card


def test_the_ask_gate_is_in_the_data_with_a_fixed_card_and_is_never_matched_by_words() -> None:
    by_id = {g.id: g for g in gates.loader.load_ruleset().gates}
    gate = by_id["gate.pregnancy_ask"]
    assert gate.card_id == ASK
    assert gate.actions == {"nutrition": "persistent_line", "activity": "persistent_line", "sleep": "allowed"}
    assert not any(m.gate_id == "gate.pregnancy_ask" for m in run(free=["pregnancy ask", "card pregnancy_ask"]).matches)


# --------------------------------------------------------------------------- context assembly


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "data" / "app.db"
    c = dbc.connect(path)
    migrate.migrate(c, backups_dir=path.parent / "backups", now=NOW)
    yield c
    c.close()


def build(conn: sqlite3.Connection) -> cx.PlanContext:
    return cx.build_context(conn, CLOCK)


@pytest.mark.parametrize(
    ("stored", "state", "value"),
    [
        ("not_set", "unknown", None),
        ("prefer_not", "declined", None),
        ("not_pregnant", "none_stated", None),
        ("trying", "provided", "planning"),
        ("pregnant", "provided", "pregnant"),
        ("postpartum", "provided", "postpartum"),
    ],
)
def test_stored_values_map_to_the_intake_vocabulary(
    conn: sqlite3.Connection, stored: str, state: str, value: str | None
) -> None:
    repo.upsert_profile(conn, int(NOW.timestamp()), adult_confirmed=1, pregnancy_status=stored)
    got = build(conn).pregnancy_status
    assert (got.state, got.value) == (state, value)


@pytest.mark.parametrize(
    ("raw", "state", "value"),
    [
        ("unknown", "unknown", None), ("not_set", "unknown", None), ("", "unknown", None), (None, "unknown", None),
        ("none", "none_stated", None), ("No", "none_stated", None), ("not pregnant", "none_stated", None),
        ("prefer_not", "declined", None), ("prefer-not-to-say", "declined", None),
        ("pregnant", "provided", "pregnant"), ("Breastfeeding", "provided", "breastfeeding"),
        ("planning", "provided", "planning"), ("trying", "provided", "planning"),
        ("banana", "unknown", None),
    ],
)  # fmt: skip
def test_normalise_pregnancy_intake(raw: str | None, state: str, value: str | None) -> None:
    got = cx.normalise_pregnancy_intake(raw)
    assert (got.state, got.value) == (state, value)


def test_intake_values_constant() -> None:
    assert set(cx.PREGNANCY_INTAKE_VALUES) == {"pregnant", "breastfeeding", "planning", "none", "prefer_not", "unknown"}


def test_sex_is_unknown_while_the_column_does_not_exist(tmp_path: Path) -> None:
    only_first = tmp_path / "mig1"
    only_first.mkdir()
    first = next(m for m in migrate.discover() if m.version == 1)
    (only_first / first.name).write_text(first.sql, encoding="utf-8")
    conn = dbc.connect(tmp_path / "old" / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "old" / "bk", now=NOW, migrations_dir=only_first)
    repo.upsert_profile(conn, int(NOW.timestamp()), adult_confirmed=1)
    assert "sex" not in {r[1] for r in conn.execute("PRAGMA table_info(profile)")}
    assert build(conn).sex.state == "unknown"
    conn.close()


def test_sex_is_read_once_the_column_exists(conn: sqlite3.Connection) -> None:
    assert "sex" in {r[1] for r in conn.execute("PRAGMA table_info(profile)")}  # added by migration 0002
    repo.upsert_profile(conn, int(NOW.timestamp()), adult_confirmed=1)
    conn.execute("UPDATE profile SET sex='male' WHERE id=1")
    assert build(conn).sex == cx.Known.provided("male")
    conn.execute("UPDATE profile SET sex='prefer_not_to_say' WHERE id=1")
    assert build(conn).sex.state == "declined"
