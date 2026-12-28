"""Settings > Notifications: master and per-kind switches, quiet hours, budget, gap, snooze, the test button, the
status line and the inbox. Only fake notifiers are used; nothing reaches a real desktop."""

from __future__ import annotations

import re
from pathlib import Path

from webhelpers import Site, visible_text

from vitalis.daemon import budget
from vitalis.daemon.notifiers import CaptureNotifier
from vitalis.db import repo
from vitalis.interfaces import DeliveryResult, Notification

PAGE = "/settings/notifications"
KINDS = ("log_sleep", "log_activity", "log_meals", "habit_checkin", "weekly_review", "log_today", "daily_actions",
         "weekly_summary")  # fmt: skip


class Broken:
    channel = "desktop"

    def send(self, notification: Notification) -> DeliveryResult:
        return DeliveryResult(ok=False, error="no session bus")


def test_page_shows_status_switches_quiet_hours_and_an_empty_inbox(site: Site) -> None:
    page = visible_text(site.text(PAGE))
    for text in ("Desktop notifications:", "Send a test notification", "21:30 to 08:00", "Snooze 15 minutes",
                 "Nothing yet", "Not running", "Prompt to log last night's sleep", "Weekly review"):  # fmt: skip
        assert text in page
    assert "Everything is off until you tick it" in page


def test_every_kind_starts_off_and_saving_turns_them_on(site: Site) -> None:
    for kind in KINDS:
        assert f'name="kind_{kind}" type="checkbox" value="1" checked' not in site.text(PAGE)
    body = {"master": "1", "budget": "2", "gap": "60", "time_log_meals": "12:15"}
    body.update({f"kind_{k}": "1" for k in ("log_sleep", "log_meals", "weekly_review")})
    assert site.web.post(PAGE, body).status_code == 303
    assert repo.get_setting(site.db, "nudge_log_sleep") is True
    assert repo.get_setting(site.db, "nudge_log_activity") is False
    assert repo.get_setting(site.db, "log_meals_time") == "12:15"
    assert budget.nudge_budget(site.db) == 2 and budget.min_gap_minutes(site.db) == 60
    page = site.text(PAGE)
    assert re.search(r'name="kind_log_sleep"[^>]* checked', page) and 'value="12:15"' in page


def test_master_switch_is_saved_and_read_by_the_daemon_rules(site: Site) -> None:
    site.web.post(PAGE, {"kind_log_today": "1"})  # master box not ticked
    assert repo.get_setting(site.db, "notify_master") is False and not budget.master_on(site.db)
    site.web.post(PAGE, {"master": "1"})
    assert budget.master_on(site.db)


def test_bad_values_are_refused_without_saving(site: Site) -> None:
    for body, text in (
        ({"budget": "9"}, "never raised"),
        ({"gap": "7"}, "minimum gap"),
        ({"time_log_meals": "25:00"}, "Prompt to note what you ate"),
        ({"budget": "many"}, "whole number"),
    ):
        page = site.web.follow(PAGE, {**body, "master": "1", "kind_log_sleep": "1"})
        assert text in page.text, body
    assert repo.get_setting(site.db, "nudge_log_sleep") is None


def test_quiet_hours_reuse_the_existing_setting_and_return_here(site: Site) -> None:
    resp = site.web.post("/settings/quiet-hours", {"start": "22:00", "end": "07:30", "next": PAGE})
    assert resp.status_code == 303 and resp.headers["location"].startswith(PAGE)
    assert "22:00 to 07:30" in visible_text(site.text(PAGE))
    assert "22:00 to 07:30" in visible_text(site.text("/settings"))
    assert 'name="start"' in site.text(PAGE)


def test_snooze_and_clear(site: Site) -> None:
    assert site.web.post(PAGE + "/snooze", {"minutes": "15"}).status_code == 303
    assert budget.snoozed(site.db, int(site.clock.now_utc().timestamp()) + 60)
    assert not budget.snoozed(site.db, int(site.clock.now_utc().timestamp()) + 16 * 60)
    assert "Snoozed until" in visible_text(site.text(PAGE))
    site.web.post(PAGE + "/snooze", {"minutes": "0"})
    assert "Not snoozed" in visible_text(site.text(PAGE))
    assert "choose 15 minutes" in site.web.follow(PAGE + "/snooze", {"minutes": "999"}).text


def test_test_button_sends_the_fixed_sentence_and_fills_the_inbox(site: Site, tmp_path: Path) -> None:
    cap = CaptureNotifier(tmp_path / "cap.jsonl")
    site.app.state.ctx.notifiers = [cap]
    resp = site.web.follow(PAGE + "/test", {})
    assert "Test notification sent" in resp.text
    sent = cap.read()
    assert sent == [{"kind": "system", "title": "Vitalis", "body": "This is a test notification. Nothing needs doing.",
                     "soft": False, "instance_id": None, "actions": []}]  # fmt: skip
    assert "This is a test notification" in visible_text(site.text(PAGE))
    assert site.count("notifications") == 1


def test_test_button_failure_is_reported_and_status_says_not_available(site: Site) -> None:
    site.app.state.ctx.notifiers = [Broken()]
    resp = site.web.follow(PAGE + "/test", {})
    assert "could not be shown" in resp.text and "no session bus" in resp.text
    status = visible_text(site.text(PAGE))
    assert "Desktop notifications: not available: the last attempt failed" in status and "not shown" in status


def test_status_says_working_after_a_delivered_desktop_notification(site: Site) -> None:
    class Good:
        channel = "desktop"

        def send(self, notification: Notification) -> DeliveryResult:
            return DeliveryResult(ok=True)

    site.app.state.ctx.notifiers = [Good()]
    site.web.post(PAGE + "/test", {})
    assert "Desktop notifications: working" in visible_text(site.text(PAGE))


def test_no_notifier_configured_is_a_clear_message_not_a_crash(site: Site) -> None:
    resp = site.web.follow(PAGE + "/test", {})
    assert resp.status_code == 200 and "no notifier configured" in resp.text


def test_the_test_notification_is_not_a_nudge(site: Site, tmp_path: Path) -> None:
    site.app.state.ctx.notifiers = [CaptureNotifier(tmp_path / "c.jsonl")]
    site.web.post(PAGE + "/test", {})
    now = site.clock.now_utc()
    assert budget.soft_sent_today(site.db, now, "Europe/London") == 0


def test_the_page_and_old_nudge_route_work_without_javascript(site: Site) -> None:
    page = site.text(PAGE)
    assert "<script" not in page
    assert site.web.post("/settings/nudges", {"budget": "1"}).status_code == 303
    assert budget.nudge_budget(site.db) == 1


def test_no_page_offers_medication_dose_or_treatment_nudges(site: Site) -> None:
    text = visible_text(site.text(PAGE)).lower()
    for word in ("dose", "dosage", "pill", "tablet", "prescri"):
        assert word not in text
