"""Red-team finding 7 (service half): an imported or tampered file cannot smuggle plan text or levels past the
guideline data, and rendering never trusts stored text. The trigger half is in tests/unit/db/test_db_migrate_0003.py.

Repro scripts (turned into tests): a11_export.py, a6_repo.py (item texts, forged levels).
"""

from __future__ import annotations

import copy
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from svc_helpers import T0, Env, epoch

from vitalis.db import connection, migrate, plan_repo, repo
from vitalis.services import export, proposals
from vitalis.services import plans as svc_plans


def populated(env: Env) -> dict[str, Any]:
    for fn in (svc_plans.propose_nutrition, svc_plans.propose_activity, svc_plans.propose_sleep):
        out = fn(env.conn, env.clock)
        assert out.proposal_id is not None
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    target = Path(env.conn.execute("PRAGMA database_list").fetchone()[2]).parent / "export.json"
    export.export_json(env.conn, target, now_utc=env.now_utc)
    return export.read_export(target)


def fresh(tmp_path: Path) -> sqlite3.Connection:
    conn = connection.connect(tmp_path / "second" / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "second" / "bk", now=T0)
    return conn


def attempt(tmp_path: Path, data: dict[str, Any]) -> sqlite3.Connection:
    conn = fresh(tmp_path)
    with pytest.raises(export.ImportRefused):
        export.import_data(conn, data, now_utc=epoch(T0))
    for table in ("plans", "plan_items", "activity_levels", "proposals"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, "all or nothing"  # noqa: S608
    return conn


def test_control_an_honest_export_imports_and_renders(env: Env, tmp_path: Path) -> None:
    data = populated(env)
    conn = fresh(tmp_path)
    assert export.import_data(conn, data, now_utc=epoch(T0)) > 0
    assert plan_repo.active_plan(conn, "nutrition") is not None
    assert [lv.minutes for lv in plan_repo.activity_levels(conn)] == [20]


def test_a_forged_item_text_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    data = copy.deepcopy(populated(env))
    data["tables"]["plan_items"][0]["text"] = "Fast for a day each week"
    attempt(tmp_path, data)


def test_a_forged_quote_or_source_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    original = populated(env)
    data = copy.deepcopy(original)
    data["tables"]["plan_items"][0]["quoted_line"] = "Eat only soup until you feel light"
    attempt(tmp_path, data)
    data = copy.deepcopy(original)
    data["tables"]["plan_items"][0]["source_url"] = "https://evil.example/diet"
    attempt(tmp_path / "again", data)


def test_an_item_with_an_unknown_rule_id_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    data = copy.deepcopy(populated(env))
    data["tables"]["plan_items"][0]["rule_id"] = "nut.forged"
    attempt(tmp_path, data)


def test_forged_text_in_a_stored_proposal_payload_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    data = copy.deepcopy(populated(env))
    for row in data["tables"]["proposals"]:
        if row["kind"] == "food_pattern_suggestions":
            row["payload_json"] = row["payload_json"].replace("Vegetables or fruit at most meals", "Skip dinner")
    for row in data["tables"]["plan_items"]:
        row["text"] = row["text"].replace("Vegetables or fruit at most meals", "Skip dinner")
    attempt(tmp_path, data)


def test_a_forged_level_jump_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    data = copy.deepcopy(populated(env))
    first = data["tables"]["activity_levels"][0]
    data["tables"]["activity_levels"].append(
        dict(first, id=first["id"] + 1, level_id=1, minutes=150, strength_days=2, change_kind="increase")
    )
    attempt(tmp_path, data)


def test_a_forged_first_level_above_the_starting_cap_is_refused_at_import(env: Env, tmp_path: Path) -> None:
    data = copy.deepcopy(populated(env))
    data["tables"]["activity_levels"][0]["minutes"] = 150
    for row in data["tables"]["proposals"]:
        if row["kind"] == "activity_plan":
            row["payload_json"] = row["payload_json"].replace('"minutes": 20', '"minutes": 150')
    attempt(tmp_path, data)


# --------------------------------------------------------------------------- render never trusts stored text


def _unprotect(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TRIGGER IF EXISTS trg_plan_items_content_immutable")


def test_render_uses_the_guideline_text_not_the_stored_text(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.proposal_id is not None
    proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    _unprotect(env.conn)
    env.conn.execute("UPDATE plan_items SET text='Fast for a day each week', quoted_line='Skip dinner'")
    shown = svc_plans.canonical_items(env.conn, env.clock, plan_repo.active_plan(env.conn, "nutrition"))  # type: ignore[arg-type]
    texts = [i.text for i in shown]
    assert "Fast for a day each week" not in texts and "Vegetables or fruit at most meals" in texts
    assert all(i.quoted_line != "Skip dinner" for i in shown)


def test_render_drops_an_item_whose_rule_is_unknown(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.proposal_id is not None
    proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    _unprotect(env.conn)
    env.conn.execute("UPDATE plan_items SET rule_id='nut.forged' WHERE position=0")
    plan = plan_repo.active_plan(env.conn, "nutrition")
    assert plan is not None
    shown = svc_plans.canonical_items(env.conn, env.clock, plan)
    assert len(shown) == len(plan.items) - 1


def test_accept_refuses_a_proposal_whose_payload_text_is_not_the_guideline_text(env: Env) -> None:
    out = svc_plans.propose_nutrition(env.conn, env.clock)
    assert out.proposal_id is not None
    env.conn.execute(
        "UPDATE proposals SET payload_json=replace(payload_json, 'Sugary drinks and sweets', 'Skip dinner') WHERE id=?",
        (out.proposal_id,),
    )
    with pytest.raises(svc_plans.PlanNotAllowed):
        proposals.accept(env.conn, out.proposal_id, now_utc=env.now_utc)
    assert env.count("plans") == 0 and repo.get_row(env.conn, "proposals", out.proposal_id)["status"] == "proposed"  # type: ignore[index]
