"""Static HTML snapshots of each page from invented data (docs/ui-snapshots), written when VITALIS_WRITE_SNAPSHOTS=1."""

from __future__ import annotations

import os
import re
from datetime import timedelta
from pathlib import Path

from webhelpers import PAGES, Site, epoch, log_item, parse_reply

from vitalis.services import logs

OUT = Path(__file__).resolve().parents[2] / "docs" / "ui-snapshots"
INVENTED = "Invented data only (Europe/London, January 2027). No real person."


def invent(site: Site) -> None:
    now = epoch(site.clock.now_utc())
    logs.log_sleep(site.db, now, "UTC", night_of="2027-01-03", bed_local="23:10", wake_local="07:05", quality=3)
    for i in range(1, 7):
        night = (site.clock.now_utc() - timedelta(days=i + 1)).date().isoformat()
        logs.log_sleep(site.db, now, "UTC", night_of=night, bed_local="23:20", wake_local="07:10", quality=3)
    for i, sev in enumerate((3, 4, 2)):
        logs.log_symptom(site.db, now + i, "UTC", symptom_as_stated="headache", severity=sev)
    logs.log_activity(site.db, now, "UTC", activity_as_stated="walk", duration_min=25)
    logs.log_lab_result(
        site.db,
        now,
        "UTC",
        analyte_as_printed="Ferritin",
        value_as_printed="41",
        unit_as_printed="ng/mL",
        range_as_printed="30 - 400 ng/mL",
        collected_date="2027-01-02",
    )
    site.web.post("/profile/goal", {"statement": "Walk after lunch most days"})
    site.web.post("/reminders/add", {"title": "Evening stretch", "when": "2027-01-04T18:00"})
    site.web.post("/appointments/add", {"title": "GP review", "when": "2027-02-01T10:30"})
    site.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache")]))


def test_every_snapshot_page_renders_from_invented_data_and_can_be_written(site: Site) -> None:
    invent(site)
    resp = site.web.post("/log/capture", {"text": "Headache since lunch."})
    pages = {
        "capture-result": resp.headers["location"],
        **{p.strip("/").replace("/", "-") or "today": p for p in PAGES},
    }
    write = os.environ.get("VITALIS_WRITE_SNAPSHOTS") == "1"
    if write:
        OUT.mkdir(parents=True, exist_ok=True)
    for name, path in pages.items():
        body = site.text(path)
        static = re.sub(
            r'<input type="hidden" name="csrf_token" value="[^"]*">',
            '<input type="hidden" name="csrf_token" value="SNAPSHOT">',
            body,
        )
        static = static.replace('href="/static/app.css"', 'href="../../src/vitalis/web/static/app.css"').replace('href="/static/appearance.css"', 'href="../../src/vitalis/web/static/appearance.css"')
        static = static.replace('href="/static/suite-tokens.css"', 'href="../../src/vitalis/web/static/suite-tokens.css"')
        # the only script is the local speech file on the Log page (no inline script, nothing external)
        assert not re.search(r'<script(?![^>]*\bsrc="/static/)', static)
        if write:
            (OUT / f"{name}.html").write_text(
                static.replace("<body>", f"<body>\n<!-- {INVENTED} Static snapshot: forms do not work. -->", 1),
                encoding="utf-8",
            )
    if write:
        assert len(list(OUT.glob("*.html"))) >= len(pages)
