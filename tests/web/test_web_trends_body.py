"""Trends draws no chart or trend line for weight and body measurements (waist, BMI, body fat, hips) or for labs: a
plain table of the entries is shown instead. Other series (symptoms, sleep, activity, heart rate) keep their chart."""

from __future__ import annotations

import pytest
from webhelpers import Site, visible_text

from vitalis.services import logs
from vitalis.web import queries

NOW = 1_800_000_000


def add_measurement(site: Site, kind: str, value: str, unit: str | None, context: str | None = None) -> None:
    site.db.execute(
        "INSERT INTO measurements(kind, value_as_stated, value_num, unit_as_stated, measured_local, context_as_stated,"
        " original_text, tz, created_utc, updated_utc) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (kind, value, float(value), unit, "2027-01-03T08:00", context, value, "UTC", NOW, NOW),
    )
    site.db.commit()


BODY = [
    ("weight", "72", "kg", None, "Measurement: weight"),
    ("weight", "158", "lb", None, "Measurement: weight"),
    ("other", "84", "cm", "waist", "Measurement: other"),
    ("other", "24.1", "kg/m2", "BMI", "Measurement: other"),
    ("other", "22", "%", "body fat", "Measurement: other"),
    ("other", "98", "cm", "hips", "Measurement: other"),
]


@pytest.mark.parametrize(("kind", "value", "unit", "context", "name"), BODY)
def test_body_series_are_marked_table_only(
    site: Site, kind: str, value: str, unit: str, context: str | None, name: str
) -> None:
    add_measurement(site, kind, value, unit, context)
    add_measurement(site, kind, str(float(value) + 1), unit, context)
    series = [s for s in queries.trend_series(site.db) if s["name"] == name]
    assert len(series) == 1 and series[0]["table_only"] is True


@pytest.mark.parametrize(("kind", "value", "unit", "context", "name"), BODY)
def test_no_chart_or_trend_line_renders_for_body_measurements(
    site: Site, kind: str, value: str, unit: str, context: str | None, name: str
) -> None:
    for i in range(4):
        add_measurement(site, kind, str(float(value) + i), unit, context)
    body = site.text("/trends")
    assert "<svg" not in body and "<polyline" not in body and "<circle" not in body
    assert "<table" in body and "<caption" in body
    assert f"{float(value) + 3:g}" in visible_text(body)


def test_other_measurements_still_chart(site: Site) -> None:
    for i in range(3):
        add_measurement(site, "heart_rate", str(60 + i), "bpm")
    series = [s for s in queries.trend_series(site.db) if s["name"] == "Measurement: heart_rate"]
    assert series and series[0]["table_only"] is False
    assert "<svg" in site.text("/trends")


def test_labs_are_tables_only(site: Site) -> None:
    for i, v in enumerate(("41", "44", "39")):
        logs.log_lab_result(
            site.db, NOW + i, "UTC", analyte_as_printed="Ferritin", value_as_printed=v, unit_as_printed="ng/mL"
        )
    body = site.text("/trends")
    series = [s for s in queries.trend_series(site.db) if s["name"] == "Lab: Ferritin"]
    assert series and series[0]["table_only"] is True
    assert "Ferritin" in body and "<table" in body
    assert "<svg" not in body and "<polyline" not in body
