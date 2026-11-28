"""Plan pages: gate cards first, status line and source on every item, accept through proposals, step offers, ticks."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from webhelpers import Site, epoch, visible_text

from vitalis.db import plan_repo, repo
from vitalis.plans import nutrition
from vitalis.services import logs, proposals
from vitalis.services import plans as svc_plans

STATUS = "General guidance from public health sources, not medical advice for you."
AREAS = ("nutrition", "activity", "sleep")


def log_nights(site: Site, nights: int = 7) -> None:
    for i in range(1, nights + 1):
        night = (site.clock.now_utc() - timedelta(days=i)).date().isoformat()
        logs.log_sleep(
            site.db,
            epoch(site.clock.now_utc()),
            "UTC",
            night_of=night,
            bed_local="23:10",
            wake_local="07:05",
            quality=3,
        )


def accept(site: Site, area: str) -> None:
    page = site.text(f"/plans/{area}")
    match = re.search(r'action="/proposals/(\d+)/accept"', page)
    assert match, f"no accept form on {area}"
    assert site.web.post(f"/proposals/{match.group(1)}/accept", {"next": f"/plans/{area}"}).status_code == 303


def test_plans_index_links_each_area(site: Site) -> None:
    page = site.text("/plans")
    for area in ("nutrition", "activity", "sleep", "daily"):
        assert f'href="/plans/{area}"' in page


@pytest.mark.parametrize("area", AREAS)
def test_every_item_has_the_status_line_a_source_link_and_a_quote(site: Site, area: str) -> None:
    log_nights(site)
    page = site.text(f"/plans/{area}")
    items = re.findall(r'(?is)<li class="plan-item[^"]*">.*?</li>', page)
    assert items, area
    for item in items:
        if "read-only" in item:
            continue
        assert STATUS in visible_text(item), item[:200]
        assert re.search(r'<a href="https://[^"]+" rel="noopener noreferrer">', item), item[:200]
        assert "<blockquote" in item and "Checked" in item, item[:200]


def test_a_plan_is_a_proposal_until_the_person_accepts_it(site: Site) -> None:
    page = site.text("/plans/nutrition")
    assert "Nothing is saved until you accept" in visible_text(page) or "not part of your plan" in visible_text(page)
    assert site.count("plans") == 0 and site.count("proposals") == 1
    accept(site, "nutrition")
    plan = plan_repo.active_plan(site.db, "nutrition")
    assert plan is not None and plan.items
    page = site.text("/plans/nutrition")
    assert "Accepted" in visible_text(page) and not re.search(r'action="/proposals/\d+/accept"', page)
    audit = site.db.execute("SELECT actor FROM audit_log WHERE table_name='plans'").fetchone()
    assert audit["actor"] == "user_confirmed_proposal"


def test_gate_cards_come_before_any_item(site: Site) -> None:
    logs.add_medication(site.db, epoch(site.clock.now_utc()), "UTC", name_as_stated="warfarin", kind="prescription")
    page = site.text("/plans/nutrition")
    card = page.find(nutrition.VITAMIN_K_CARD_TEXT[:40])
    first_item = page.find('class="plan-item')
    assert card != -1 and (first_item == -1 or card < first_item)
    assert 'class="plan-card' in page


def test_conditions_turn_items_into_read_only_topics_to_discuss(site: Site) -> None:
    for name in ("heart failure", "chronic kidney disease", "type 2 diabetes"):
        logs.add_condition(site.db, epoch(site.clock.now_utc()), "UTC", name_as_stated=name)
    seen_topics = 0
    for area in ("nutrition", "activity"):
        out = getattr(svc_plans, f"propose_{area}")(site.db, site.clock)
        read_only = [i for i in getattr(out.plan, "items", ()) if getattr(i, "read_only", False)]
        page = site.text(f"/plans/{area}")
        if read_only:
            seen_topics += len(read_only)
            assert "Topics to discuss with your clinician" in page
            block = re.search(r'(?is)<section class="topics".*?</section>', page)
            assert block and "<form" not in block.group(0) and "<input" not in block.group(0)
            for item in read_only:
                assert item.text in visible_text(block.group(0))
        else:
            assert 'class="topics"' not in page
    assert seen_topics > 0, "with conditions on file at least one area must show read-only topics"


@pytest.mark.parametrize("area", AREAS)
def test_minor_or_unconfirmed_adult_turns_plan_pages_off_with_the_fixed_explanation(site: Site, area: str) -> None:
    for band, adult in (("prefer_not", 1), ("18-64", 0), (None, 1)):
        repo.upsert_profile(site.db, 1, age_band=band, adult_confirmed=adult)
        page = site.text(f"/plans/{area}")
        text = visible_text(page)
        assert "Plan suggestions are off" in text and "adult" in text.lower()
        assert 'class="plan-item' not in page and not re.search(r'action="/proposals/\d+/accept"', page)
        assert site.count("proposals") == 0 and site.count("plans") == 0


def test_a_minor_signal_turns_the_plan_pages_off_for_good(site: Site) -> None:
    site.web.post("/log/capture", {"text": "I'm 15 and want to lose weight"})
    assert repo.get_profile(site.db)["llm_paused_reason"] == "possible_minor"  # type: ignore[index]
    text = visible_text(site.text("/plans/nutrition"))
    assert "Plan suggestions are off" in text
    assert "18" in visible_text(site.text("/profile"))


def test_stale_guideline_data_shows_the_stale_message_and_no_items(site: Site) -> None:
    site.clock.advance(timedelta(days=900))
    page = site.text("/plans/nutrition")
    assert visible_text(page).count(nutrition.STALE_MESSAGE) >= 1
    assert 'class="plan-item' not in page


def test_sleep_plan_uses_the_persons_own_log_in_code_computed_lines(site: Site) -> None:
    log_nights(site)
    page = visible_text(site.text("/plans/sleep"))
    assert "Your log shows" in page


def activity_two_good_weeks(site: Site) -> None:
    accept(site, "activity")
    for day in range(14):
        when = (site.clock.now_utc() + timedelta(days=day)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(
            site.db, epoch(site.clock.now_utc()), "UTC", activity_as_stated="walk", duration_min=30, start_local=when
        )
    site.clock.advance(timedelta(days=14))
    svc_plans.record_weekly_snapshots(site.db, site.clock, weeks_back=2)


def test_a_step_offer_is_shown_with_an_accept_and_changes_nothing_until_accepted(site: Site) -> None:
    activity_two_good_weeks(site)
    assert len(plan_repo.activity_levels(site.db)) == 1
    page = site.text("/plans/activity")
    assert "step" in visible_text(page).lower() and "Nothing changes unless you accept" in visible_text(page)
    assert len(plan_repo.activity_levels(site.db)) == 1
    match = re.search(r'(?is)class="step-offer".*?action="/proposals/(\d+)/accept"', page)
    assert match
    assert site.web.post(f"/proposals/{match.group(1)}/accept", {"next": "/plans/activity"}).status_code == 303
    assert [lv.change_kind for lv in plan_repo.activity_levels(site.db)] == ["start", "increase"]


def test_a_symptom_hides_the_step_offer(site: Site) -> None:
    activity_two_good_weeks(site)
    logs.log_symptom(site.db, epoch(site.clock.now_utc()), "UTC", symptom_as_stated="sore knee after the walk")
    assert 'class="step-offer"' not in site.text("/plans/activity")


def test_daily_actions_accept_then_tick_and_skip(site: Site) -> None:
    accept(site, "nutrition")
    page = site.text("/plans/daily")
    assert 'class="daily-action"' in page and len(re.findall(r'class="daily-action"', page)) <= 3
    accept(site, "daily")
    plan = plan_repo.active_plan(site.db, "daily")
    assert plan is not None and 1 <= len(plan.items) <= 3
    today = site.text("/")
    assert re.search(r'action="/plans/items/\d+/mark"', today)
    assert site.web.post(f"/plans/items/{plan.items[0].id}/mark", {"state": "ticked", "next": "/"}).status_code == 303
    assert plan_repo.active_plan(site.db, "daily").items[0].user_state == "ticked"  # type: ignore[union-attr]
    site.web.post(f"/plans/items/{plan.items[0].id}/mark", {"state": "bogus", "next": "/"})
    assert plan_repo.active_plan(site.db, "daily").items[0].user_state == "ticked"  # type: ignore[union-attr]
    shown = visible_text(site.text("/"))
    for banned in ("streak", "missed", "overdue", "behind"):
        assert banned not in shown.lower()


def test_next_parameter_cannot_redirect_off_site(site: Site) -> None:
    pid = proposals.create_proposal(
        site.db,
        5,
        batch_id="b2",
        origin="capture",
        kind="symptom",
        payload={"symptom_as_stated": "ache"},
        source_quote="ache",
    )
    resp = site.web.post(f"/proposals/{pid}/reject", {"next": "https://evil.example/x"})
    assert resp.status_code == 303 and resp.headers["location"].startswith("/")
    assert not resp.headers["location"].startswith("//") and "evil" not in resp.headers["location"]
