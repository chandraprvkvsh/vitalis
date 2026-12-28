"""GET /api/health (no personal data) and the read-only timeline downloads."""

from __future__ import annotations

import csv
import io

from webhelpers import Site

from vitalis import __version__
from vitalis.services import logs


def test_health_reports_version_and_db_and_nothing_personal(site: Site) -> None:
    logs.log_symptom(site.db, 1_800_000_000, "UTC", symptom_as_stated="SECRETSYMPTOM")
    resp = site.web.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__, "db": "ok"}
    assert "SECRETSYMPTOM" not in resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["content-type"].startswith("application/json")


def test_health_follows_the_host_rule(site: Site) -> None:
    assert site.web.get("/api/health", headers={"Host": "evil.example"}).status_code in (400, 403)


def test_health_says_degraded_without_details_when_the_db_is_unreachable(site: Site, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from vitalis.web.routes import health

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("/home/someone/secret/path/app.db is locked")

    monkeypatch.setattr(health, "ping", boom)
    resp = site.web.get("/api/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "version": __version__, "db": "unreachable"}
    assert "secret" not in resp.text


def test_timeline_csv_download_is_read_only_and_formula_safe(site: Site) -> None:
    logs.log_mood(site.db, 1_800_000_000, "UTC", mood_as_stated="=1+1")
    logs.log_lab_result(site.db, 1_800_000_000, "UTC", analyte_as_printed="ALT", value_as_printed="34",
                        unit_as_printed="U/L", flag_as_printed="H", collected_date="2027-01-03")  # fmt: skip
    before = site.count("audit_log")
    resp = site.web.get("/settings/export/timeline.csv")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"] and resp.headers["cache-control"] == "no-store"
    rows = list(csv.reader(io.StringIO(resp.text, newline="")))
    assert rows[0] == ["when", "type", "entry"]
    assert ["2027-01-03", "Lab result", "ALT 34 U/L H"] in rows
    assert any(r[2] == "'=1+1" for r in rows)
    assert site.count("audit_log") == before


def test_timeline_markdown_download(site: Site) -> None:
    logs.add_medication(site.db, 1_800_000_000, "UTC", name_as_stated="Metformin", kind="prescription",
                        dose_as_stated="500 mg")  # fmt: skip
    resp = site.web.get("/settings/export/timeline.md")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/markdown")
    assert "Metformin 500 mg" in resp.text and "This file contains your health information" in resp.text


def test_timeline_downloads_obey_the_host_rule(site: Site) -> None:
    for ext in ("csv", "md"):
        r = site.web.get(f"/settings/export/timeline.{ext}", headers={"Host": "evil.example"})
        assert r.status_code in (400, 403)
