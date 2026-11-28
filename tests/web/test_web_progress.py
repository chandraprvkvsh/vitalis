# ruff: noqa: E501
"""Trends page additions (phase H16): progress tables and SVG, adaptation notes and history, accept routes unchanged."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest
from webhelpers import HOSTILE, HOSTILE_ESCAPED_MARKER, ORIGIN, Site, epoch, visible_text

from vitalis.db import plan_repo, repo
from vitalis.plans import adapt
from vitalis.services import logs
from vitalis.services import plans as svc_plans

BANNED = re.compile(
    r"\b(?:diagnos\w*|on track|off track|behind|ahead|streaks?|scores?|goals? met|lazy|fail\w*|missed|shame\w*|"
    r"good|bad|great|well done|keep it up|improv\w*|worse|better|healthy|normal|abnormal|poor|success\w*|points?|"
    r"calor\w*|weights?)\b",
    re.I,
)
SRC = Path(__file__).resolve().parents[2] / "src" / "vitalis" / "web"


def block(page: str, section_id: str) -> str:
    match = re.search(rf'(?is)<section[^>]*id="{section_id}".*?</section>', page)
    assert match, section_id
    return match.group(0)


def walks(site: Site, days: int = 14) -> None:
    for d in range(1, days + 1):
        when = (site.clock.now_utc() - timedelta(days=d)).strftime("%Y-%m-%dT07:30")
        logs.log_activity(site.db, epoch(site.clock.now_utc()) - d * 86400, "UTC", activity_as_stated="walk", duration_min=30, start_local=when)


def accept_activity(site: Site) -> None:
    walks(site)
    page = site.text("/plans/activity")
    match = re.search(r'action="/proposals/(\d+)/accept"', page)
    assert match
    assert site.web.post(f"/proposals/{match.group(1)}/accept", {"next": "/plans/activity"}).status_code == 303


def poor_nights(site: Site, n: int = 4) -> None:
    for d in range(1, n + 1):
        night = (site.clock.now_utc() - timedelta(days=d)).date().isoformat()
        logs.log_sleep(site.db, epoch(site.clock.now_utc()) - d * 86400, "UTC", night_of=night, bed_local="23:10", wake_local="07:05", quality=2)


def test_trends_keeps_its_existing_content_and_adds_the_progress_sections(site: Site) -> None:
    page = site.text("/trends")
    assert "Entries in the last 28 days" in page
    for sid in ("progress-activity", "progress-sleep", "progress-energy", "progress-symptoms", "progress-adherence", "progress-labs", "adaptation-h"):
        assert f'id="{sid}"' in page, sid


def test_the_coverage_footer_stays_on_trends(site: Site) -> None:
    page = site.text("/trends")
    assert '<footer class="site">' in page and 'class="coverage"' in page and 'href="/safety"' in page


def test_progress_tables_are_accessible_and_charts_have_titles(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    page = site.text("/trends")
    sec = block(page, "progress-activity")
    assert "<caption>" in sec and 'scope="col"' in sec and 'scope="row"' in sec
    assert '<svg' in sec and 'role="img"' in sec and "<title>" in sec and "aria-label=" in sec
    assert "Minutes planned" in sec and "Minutes logged" in sec


def test_no_judgement_words_in_any_new_section(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    logs.log_symptom(site.db, epoch(site.clock.now_utc()), "UTC", symptom_as_stated="mild headache")
    page = site.text("/trends")
    text = " ".join(visible_text(block(page, sid)) for sid in ("progress-activity", "progress-sleep", "progress-energy", "progress-symptoms", "progress-adherence", "progress-labs", "adaptation-h"))
    assert not BANNED.search(text), BANNED.search(text)
    assert not re.search(r"\d\s*%", text)


def test_symptom_section_shows_counts_only_never_the_words(site: Site) -> None:
    logs.log_symptom(site.db, epoch(site.clock.now_utc()) - 86400, "UTC", symptom_as_stated="zebra-stripe rash", severity=4)
    sec = visible_text(block(site.text("/trends"), "progress-symptoms"))
    assert "zebra" not in sec and "Symptom entries" in sec


def test_labs_show_as_printed_with_the_printed_range_and_no_direction_cue(site: Site) -> None:
    logs.log_lab_result(site.db, epoch(site.clock.now_utc()), "UTC", analyte_as_printed="Ferritin", value_as_printed="12", unit_as_printed="ug/L", range_as_printed="15 - 150", flag_as_printed="LOW")
    sec = block(site.text("/trends"), "progress-labs")
    text = visible_text(sec)
    assert "Ferritin" in text and "12" in text and "ug/L" in text and "15 - 150" in text
    assert "LOW" not in sec and not re.search(r"[↑↓▲▼]|class=\"(?:high|low|bad|good|red|green|alert)", sec)


def test_hostile_text_is_escaped_in_the_labs_table(site: Site) -> None:
    logs.log_lab_result(site.db, epoch(site.clock.now_utc()), "UTC", analyte_as_printed=HOSTILE, value_as_printed="7", unit_as_printed=HOSTILE, range_as_printed=HOSTILE)
    page = site.text("/trends")
    assert "<script>alert(1)" not in page and "<img src=x" not in page
    assert HOSTILE_ESCAPED_MARKER in block(page, "progress-labs")


def test_a_hold_is_shown_as_a_note_and_history_uses_fixed_copy(site: Site) -> None:
    accept_activity(site)
    logs.log_mood(site.db, epoch(site.clock.now_utc()), "UTC", mood_as_stated="very low energy", rating=1, logged_local=(site.clock.now_utc() - timedelta(days=1)).strftime("%Y-%m-%dT09:00"))
    page = site.text("/trends")
    assert adapt.history_text("hold", "low_energy") in visible_text(block(page, "adaptation-h"))
    assert site.web.post("/trends/adapt").status_code == 303
    page = site.text("/trends")
    hist = visible_text(block(page, "adaptation-history"))
    assert adapt.history_text("hold", "low_energy") in hist
    assert [r["reason_code"] for r in site.rows("plan_adaptations")] == ["low_energy"]


def test_viewing_trends_never_writes(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    before = [site.count(t) for t in ("plans", "plan_adaptations", "proposals", "audit_log", "activity_levels")]
    for _ in range(2):
        site.text("/trends")
    assert [site.count(t) for t in ("plans", "plan_adaptations", "proposals", "audit_log", "activity_levels")] == before


def test_review_then_accept_lowers_the_plan_and_nothing_changes_before_accept(site: Site) -> None:
    accept_activity(site)
    start = plan_repo.current_activity_level(site.db)
    assert start is not None
    poor_nights(site)
    assert site.web.post("/trends/adapt").status_code == 303
    assert plan_repo.current_activity_level(site.db) == start  # a proposal only
    page = site.text("/trends")
    match = re.search(r'action="/proposals/(\d+)/accept"', block(page, "adaptation-h"))
    assert match and "Accept the smaller week" in page
    assert f"{start.minutes - 10} minutes" in visible_text(block(page, "adaptation-h"))
    resp = site.web.post(f"/proposals/{match.group(1)}/accept", {"next": "/trends"})
    assert resp.status_code == 303 and resp.headers["location"].startswith("/trends")
    now = plan_repo.current_activity_level(site.db)
    assert now is not None and now.minutes == start.minutes - 10 and now.change_kind == "reduce"


def test_a_new_symptom_shows_only_the_fixed_cards_and_no_accept_button(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    logs.log_symptom(site.db, epoch(site.clock.now_utc()), "UTC", symptom_as_stated="chest pain and sweating")
    logs.log_symptom(site.db, epoch(site.clock.now_utc()), "UTC", symptom_as_stated="zebra-stripe knee")
    page = site.text("/trends")
    sec = block(page, "adaptation-h")
    assert adapt.SYMPTOM_PAUSE_TEXT in visible_text(sec) and "/accept" not in sec and "smaller week" not in visible_text(sec)
    assert "zebra" not in visible_text(sec) and "sweating" not in visible_text(sec)


def test_ed_caution_shows_the_freeze_note_and_no_proposal(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    repo.upsert_profile(site.db, epoch(site.clock.now_utc()), ed_caution_until_utc=epoch(site.clock.now_utc()) + 86400)
    sec = block(site.text("/trends"), "adaptation-h")
    assert adapt.history_text("frozen", "ed_caution") in visible_text(sec) and "/accept" not in sec
    assert site.web.post("/trends/adapt").status_code == 303
    assert site.count("proposals") == 1 and [r["kind"] for r in site.rows("proposals")] == ["activity_plan"]


def test_stale_data_shows_the_fixed_refusal(site: Site) -> None:
    accept_activity(site)
    site.clock.advance(timedelta(days=800))
    sec = visible_text(block(site.text("/trends"), "adaptation-h"))
    assert adapt.STALE_MESSAGE in sec


def test_minor_pause_hides_the_plan_parts_of_trends(site: Site) -> None:
    repo.upsert_profile(site.db, epoch(site.clock.now_utc()), llm_paused_reason="possible_minor")
    page = site.text("/trends")
    assert 'id="progress-adherence"' not in page and 'id="adaptation-h"' not in page and 'id="progress-sleep"' in page


# ---- CSRF and Origin rules are unchanged for the routes that change anything


@pytest.mark.parametrize("path", ["/trends/adapt"])
def test_post_routes_refuse_a_missing_or_wrong_token_and_origin(site: Site, path: str) -> None:
    assert site.web.post(path, csrf=False).status_code == 403
    assert site.web.post(path, csrf="wrong").status_code == 403
    assert site.web.post(path, origin=None).status_code == 403
    assert site.web.post(path, origin="http://evil.example").status_code == 403
    assert site.web.post(path, origin="null").status_code == 403
    assert site.web.post(path, origin=ORIGIN).status_code == 303


def test_the_accept_route_still_needs_csrf_and_origin(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    site.web.post("/trends/adapt")
    pid = int(re.search(r'action="/proposals/(\d+)/accept"', block(site.text("/trends"), "adaptation-h")).group(1))  # type: ignore[union-attr]
    assert site.web.post(f"/proposals/{pid}/accept", csrf=False).status_code == 403
    assert site.web.post(f"/proposals/{pid}/accept", origin="http://evil.example").status_code == 403
    assert plan_repo.current_activity_level(site.db).change_kind == "start"  # type: ignore[union-attr]


def test_get_to_the_review_route_is_not_allowed(site: Site) -> None:
    assert site.web.get("/trends/adapt").status_code == 405


def test_the_new_templates_use_no_safe_filter_and_no_inline_script_or_style() -> None:
    for path in (SRC / "templates").glob("trends*.html"):
        text = path.read_text(encoding="utf-8")
        assert "|safe" not in text and "Markup" not in text, path.name
        assert "<script" not in text and "style=" not in text, path.name


def test_nothing_in_the_new_page_calls_the_model(site: Site) -> None:
    accept_activity(site)
    poor_nights(site)
    site.web.post("/trends/adapt")
    site.text("/trends")
    assert site.llm.calls == [] and site.backstop.calls == 0
    assert svc_plans is not None
