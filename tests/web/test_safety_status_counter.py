"""`GET /api/v1/safety/status`: two counters (checks, crisis verdicts), read-only, never the text (crisis v7)."""

from __future__ import annotations

import logging

import pytest
from webhelpers import ORIGIN, Site

from vitalis.web.routes import safety_check as route

CANARY = "ZQXSTATUS5520"


def _ask(site: Site, text: str) -> None:
    r = site.web.request(
        "POST",
        route.PATH,
        json={"text": text, "phase": "input", "scope": "ask"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": site.web.token, "Content-Type": "application/json"},
    )
    assert r.status_code == 200, r.text


def test_the_counter_counts_crisis_verdicts_and_nothing_else(
    site: Site, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(route, "COUNTS", {"checks": 0, "crisis": 0})
    with caplog.at_level(logging.DEBUG):
        _ask(site, f"{CANARY} I wish I was never born")
        _ask(site, f"{CANARY} how did I sleep this week")
        _ask(site, "मुझे जीने का मन नहीं")
        r = site.web.get(route.STATUS_PATH)
    assert r.status_code == 200 and r.json() == {"checks": 3, "crisis": 2}
    assert r.headers["cache-control"] == "no-store"
    assert CANARY not in r.text and CANARY not in caplog.text


def test_the_status_is_read_only(site: Site) -> None:
    r = site.web.request(
        "POST", route.STATUS_PATH, json={"checks": 0},
        headers={"Origin": ORIGIN, "X-CSRF-Token": site.web.token, "Content-Type": "application/json"},
    )  # fmt: skip
    assert r.status_code == 405
