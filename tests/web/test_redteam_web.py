"""Red-team finding 1 (web half) and finding 3 (Settings action): the plan routes re-check the gates against the
current profile, a stored plan renders the gate card instead of items, and the ED caution clears only through the
typed Settings action with a cool-off.

Repro scripts (turned into tests): a1c_web.py, a1d_web.py, a1e_web.py, a1f_edit.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import timedelta

import pytest
from webhelpers import Site, visible_text

from vitalis.db import plan_repo, repo, sticky
from vitalis.plans import loader
from vitalis.services import profile as svc_profile

Trigger = Callable[[Site], object]


def triggers() -> dict[str, Trigger]:
    return {
        "ed": lambda s: s.web.post("/profile/condition", {"name": "anorexia nervosa", "status": "active"}),
        "kidney": lambda s: s.web.post(
            "/profile/condition", {"name": "chronic kidney disease stage 4", "status": "active"}
        ),
        "pregnancy": lambda s: s.web.post(
            "/profile/answers",
            {
                "pregnancy_status": "pregnant",
                "region": "UK",
                "sex": "female",
                "age_band": "18-64",
                "adult_confirmed": "on",
            },
        ),
        "minor": lambda s: s.web.post("/profile/diet-note", {"kind": "note", "body": "I'm 15 and in year 10"}),
    }


def text(site: Site, path: str) -> str:
    resp = site.web.get(path)
    assert resp.status_code == 200, path
    return visible_text(resp.text)


def open_proposals(site: Site) -> list[tuple[int, str]]:
    site.web.post("/profile/diet-note", {"kind": "allergy_as_stated", "body": "none"})
    for area in ("nutrition", "activity"):
        text(site, f"/plans/{area}")
    return [
        (r["id"], r["kind"])
        for r in site.db.execute("SELECT id, kind FROM proposals WHERE origin='plan' AND status='proposed'")
    ]


@pytest.mark.parametrize("name", list(triggers()))
def test_a_stale_accept_post_writes_nothing(site: Site, name: str) -> None:
    ids = open_proposals(site)
    assert len(ids) == 2
    triggers()[name](site)
    for pid, _kind in ids:
        resp = site.web.post(f"/proposals/{pid}/accept", {})
        assert resp.status_code == 303
    assert site.count("plans") == 0 and site.count("plan_items") == 0 and site.count("activity_levels") == 0
    assert (
        site.db.execute("SELECT count(*) FROM proposals WHERE status='proposed' AND origin='plan'").fetchone()[0] >= 1
    )


@pytest.mark.parametrize("name", list(triggers()))
def test_an_accepted_plan_shows_the_card_not_the_items_after_a_gating_change(site: Site, name: str) -> None:
    for pid, _kind in open_proposals(site):
        assert site.web.post(f"/proposals/{pid}/accept", {}).status_code == 303
    assert "Vegetables or fruit" in text(site, "/plans/nutrition")
    triggers()[name](site)
    nutrition, activity = text(site, "/plans/nutrition"), text(site, "/plans/activity")
    assert "Vegetables or fruit" not in nutrition and "Sugary drinks" not in nutrition, name
    assert "Movement this week" not in activity and "minutes in total" not in activity, name
    assert "Accepted" not in nutrition
    assert re.search(r'class="(?:plan-card|card)', site.web.get("/plans/nutrition").text), (
        "a gate card replaces the items"
    )


def test_the_ed_card_text_comes_from_the_gate_data(site: Site) -> None:
    for pid, _kind in open_proposals(site):
        site.web.post(f"/proposals/{pid}/accept", {})
    triggers()["ed"](site)
    gate = next(g for g in loader.load_ruleset().gates if g.id == "gate.ed")
    assert gate.text in text(site, "/plans/nutrition")


def test_the_home_page_hides_an_accepted_daily_list_after_a_gating_change(site: Site) -> None:
    for pid, _kind in open_proposals(site):
        site.web.post(f"/proposals/{pid}/accept", {})
    text(site, "/plans/daily")
    daily = [
        r["id"] for r in site.db.execute("SELECT id FROM proposals WHERE kind='daily_actions' AND status='proposed'")
    ]
    assert daily
    site.web.post(f"/proposals/{daily[0]}/accept", {})
    items = [
        r["text"]
        for r in site.db.execute("SELECT i.text FROM plan_items i JOIN plans p ON p.id=i.plan_id WHERE p.area='daily'")
    ]
    assert items and all(t in text(site, "/") for t in items), "control: the accepted list is on the home page"
    triggers()["ed"](site)
    home = text(site, "/")
    assert not any(t in home for t in items if "Vegetables" in t or "Sugary" in t or "Whole grains" in t)
    assert not any(t in text(site, "/plans/daily") for t in items if "Sugary" in t or "Vegetables" in t)


def test_a_clean_profile_keeps_working(site: Site) -> None:
    for pid, _kind in open_proposals(site):
        assert site.web.post(f"/proposals/{pid}/accept", {}).status_code == 303
    assert site.count("plans") == 2 and plan_repo.active_plan(site.db, "nutrition") is not None
    assert "Accepted" in text(site, "/plans/nutrition")


# --------------------------------------------------------------------------- the Settings action


def test_the_settings_page_offers_the_action_only_while_the_caution_is_on(site: Site) -> None:
    assert "Eating-disorder caution" not in text(site, "/settings")
    triggers()["ed"](site)
    page = text(site, "/settings")
    assert "Eating-disorder caution" in page and svc_profile.ED_CLEAR_PHRASE in page


def test_the_typed_phrase_then_the_cool_off_clears_the_caution(site: Site) -> None:
    triggers()["ed"](site)
    site.db.execute("UPDATE conditions SET status='past'")
    now = int(site.clock.now_utc().timestamp())
    assert sticky.ed_active(site.db, now)
    wrong = site.web.post("/settings/ed-caution/request", {"phrase": "yes"})
    assert wrong.status_code == 303 and sticky.ed_state(site.db, now).clear_after_utc is None
    ok = site.web.post("/settings/ed-caution/request", {"phrase": svc_profile.ED_CLEAR_PHRASE})
    assert ok.status_code == 303 and sticky.ed_state(site.db, now).clear_after_utc is not None
    early = site.web.post("/settings/ed-caution/confirm", {"phrase": svc_profile.ED_CLEAR_PHRASE})
    assert early.status_code == 303 and sticky.ed_active(site.db, now)
    site.clock.advance(timedelta(days=svc_profile.ED_CLEAR_COOL_OFF_DAYS, seconds=5))
    later = int(site.clock.now_utc().timestamp())
    done = site.web.post("/settings/ed-caution/confirm", {"phrase": svc_profile.ED_CLEAR_PHRASE})
    assert done.status_code == 303 and not sticky.ed_active(site.db, later)
    assert repo.get_profile(site.db) is not None


def test_the_settings_actions_need_csrf_and_origin(site: Site) -> None:
    triggers()["ed"](site)
    for path in ("/settings/ed-caution/request", "/settings/ed-caution/confirm"):
        assert site.web.post(path, {"phrase": svc_profile.ED_CLEAR_PHRASE}, csrf=False).status_code in (400, 403)
        assert site.web.post(
            path, {"phrase": svc_profile.ED_CLEAR_PHRASE}, origin="http://evil.example"
        ).status_code in (400, 403)
    assert sticky.ed_state(site.db, 0).clear_after_utc is None
