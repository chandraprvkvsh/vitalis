"""The reword seam: `plans/reword.py` (H17) exports `reword_plan`, not `reword_plan_items`.

`services/plans.py` used to import a function that does not exist, so wording was never personalised.
The seam now accepts a `PlanReworder` that wraps the real `reword_plan` (with its gates) and re-checks the result.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest
from webhelpers import T0, FakeLLM

from vitalis.clock import FakeClock
from vitalis.db import connection, migrate, repo
from vitalis.plans import context, gates, reword
from vitalis.services import plans as svc_plans
from vitalis.services import profile as svc_profile


def test_the_real_h17_module_exports_reword_plan_and_not_reword_plan_items() -> None:
    assert callable(reword.reword_plan) and not hasattr(reword, "reword_plan_items")
    params = list(inspect.signature(reword.reword_plan).parameters)
    assert params == ["plan", "tasks", "gate", "preferences", "allergens", "gate_ctx"]


def test_the_services_seam_has_no_dead_import_of_the_guessed_name() -> None:
    source = inspect.getsource(svc_plans)
    assert 'getattr(module, "reword_plan_items"' not in source


@pytest.fixture
def conn(tmp_path: Path):  # type: ignore[no-untyped-def]
    c = connection.connect(tmp_path / "app.db")
    migrate.migrate(c, backups_dir=tmp_path / "b", now=T0)
    repo.upsert_profile(
        c,
        int(T0.timestamp()),
        adult_confirmed=1,
        age_band="18-64",
        region="UK",
        pregnancy_status="not_pregnant",
        sex="other",
    )
    yield c
    c.close()


def make_reworder(conn, llm: FakeLLM, clock: FakeClock) -> svc_plans.PlanReworder:  # type: ignore[no-untyped-def]
    tasks = svc_profile.make_tasks(conn, llm)  # type: ignore[arg-type]
    ctx = context.build_context(conn, clock)
    gate = gates.evaluate_gates(ctx)
    return svc_plans.PlanReworder(
        tasks=tasks,
        gate=gate,
        preferences=(),
        allergens=None,
        gate_ctx=svc_profile.gate_context(conn, int(clock.now_utc().timestamp())),
    )


def test_a_plan_reworder_is_called_with_the_plan_and_its_gated_result_is_shown(conn) -> None:  # type: ignore[no-untyped-def]
    clock = FakeClock(T0)
    seen: list[object] = []

    class Fake(svc_plans.PlanReworder):
        def __call__(self, plan):  # type: ignore[no-untyped-def]
            import dataclasses

            seen.append(plan)
            items = tuple(dataclasses.replace(i, text=i.text.replace("Vegetables or fruit", "Fruit or vegetables")) for i in plan.items)  # noqa: E501
            return reword.RewordResult(
                dataclasses.replace(plan, items=items), reword.RewordAudit(plan_area(plan), "ok", True)
            )

    def plan_area(plan) -> str:  # type: ignore[no-untyped-def]
        return "nutrition"

    llm = FakeLLM()
    base = make_reworder(conn, llm, clock)
    fake = Fake(base.tasks, base.gate, base.preferences, base.allergens, base.gate_ctx)
    out = svc_plans.propose_nutrition(conn, clock, reword=fake)
    assert seen and out.reworded is True and "Fruit or vegetables" in out.text
    assert conn.execute("SELECT count(*) FROM plan_items").fetchone()[0] == 0  # display only; storage stays canonical


def test_a_plan_reworder_result_with_a_new_number_falls_back_to_the_fixed_text(conn) -> None:  # type: ignore[no-untyped-def]
    clock = FakeClock(T0)
    import dataclasses

    class Bad(svc_plans.PlanReworder):
        def __call__(self, plan):  # type: ignore[no-untyped-def]
            items = tuple(dataclasses.replace(i, text=i.text + " Aim for 500 kcal") for i in plan.items)
            return reword.RewordResult(
                dataclasses.replace(plan, items=items), reword.RewordAudit("nutrition", "ok", True)
            )

    base = make_reworder(conn, FakeLLM(), clock)
    plain = svc_plans.propose_nutrition(conn, clock)
    out = svc_plans.propose_nutrition(
        conn, clock, reword=Bad(base.tasks, base.gate, base.preferences, base.allergens, base.gate_ctx)
    )
    assert out.reworded is False and out.text == plain.text


def test_the_real_reword_plan_through_the_seam_keeps_the_fixed_text_when_the_model_says_nothing(conn) -> None:  # type: ignore[no-untyped-def]
    clock = FakeClock(T0)
    base = make_reworder(conn, FakeLLM(), clock)
    plain = svc_plans.propose_nutrition(conn, clock)
    out = svc_plans.propose_nutrition(conn, clock, reword=base)
    assert out.reworded is False and out.text == plain.text
    assert datetime.now(UTC).year >= 2026
