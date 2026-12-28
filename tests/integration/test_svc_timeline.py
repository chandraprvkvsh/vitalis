"""Timeline export (CSV and Markdown): only what is stored, as stated, no interpretation, formula-safe CSV."""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path

import pytest
from svc_helpers import Env

from vitalis.services import logs
from vitalis.services import timeline as tl

TZ = "UTC"


def seed(env: Env) -> None:
    n = env.now_utc
    logs.log_symptom(env.conn, n, TZ, symptom_as_stated="Headache", severity=3, onset_local="2027-01-02T08:00")
    logs.log_meal(env.conn, n, TZ, meal_text="Porridge", eaten_local="2027-01-01T07:30")
    logs.log_lab_result(
        env.conn, n, TZ, analyte_as_printed="ALT", value_as_printed="34", unit_as_printed="U/L",
        range_as_printed="7 - 56", flag_as_printed="H", collected_date="2027-01-03",
    )  # fmt: skip
    logs.add_medication(
        env.conn, n, TZ, name_as_stated="Metformin", kind="prescription", dose_as_stated="500 mg",
        schedule_as_stated="twice a day",
    )  # fmt: skip


def parse(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline="")))


def test_rows_are_chronological_and_as_stated(env: Env) -> None:
    seed(env)
    rows = tl.timeline_rows(env.conn)
    assert [r.kind for r in rows][:3] == ["Meal", "Symptom", "Lab result"]
    by_kind = {r.kind: r.text for r in rows}
    assert by_kind["Lab result"] == "ALT 34 U/L 7 - 56 H"  # exactly as printed, no interpretation added
    assert by_kind["Medicine"] == "Metformin 500 mg twice a day"
    assert by_kind["Symptom"].startswith("Headache")


def test_csv_has_header_and_one_row_per_entry(env: Env) -> None:
    seed(env)
    out = parse(tl.render_csv(tl.timeline_rows(env.conn)))
    assert out[0] == ["when", "type", "entry"]
    assert len(out) == 1 + 4
    assert ["2027-01-03", "Lab result", "ALT 34 U/L 7 - 56 H"] in out


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_neutralises_formula_cells(env: Env, lead: str) -> None:
    payload = f'{lead}HYPERLINK("http://x","y")'
    logs.log_mood(env.conn, env.now_utc, TZ, mood_as_stated=payload)
    cells = [c for row in parse(tl.render_csv(tl.timeline_rows(env.conn)))[1:] for c in row]
    assert payload not in cells
    assert "'" + payload in cells
    for cell in cells:
        assert cell[:1] not in tl.FORMULA_LEADS


def test_csv_leaves_ordinary_text_untouched() -> None:
    assert tl.csv_cell("Headache - mild") == "Headache - mild"
    assert tl.csv_cell("") == ""


def test_markdown_has_notice_and_every_entry(env: Env) -> None:
    seed(env)
    text = tl.render_markdown(tl.timeline_rows(env.conn))
    assert text.startswith("# Health timeline export")
    assert "This file contains your health information" in text
    assert "ALT 34 U/L 7 - 56 H" in text and "Metformin 500 mg twice a day" in text


def test_soft_deleted_rows_are_left_out(env: Env) -> None:
    res = logs.log_mood(env.conn, env.now_utc, TZ, mood_as_stated="calm")
    env.conn.execute("UPDATE mood_log SET deleted_utc=? WHERE id=?", (env.now_utc, res.row_id))
    assert tl.timeline_rows(env.conn) == []


def test_export_files_are_private_and_never_follow_symlinks(env: Env, tmp_path: Path) -> None:
    seed(env)
    dest = tl.export_timeline(env.conn, tmp_path / "t.csv", "csv")
    assert (os.stat(dest).st_mode & 0o777) == 0o600 and parse(dest.read_text())[0] == ["when", "type", "entry"]
    link = tmp_path / "link.md"
    link.symlink_to(tmp_path / "elsewhere.md")
    with pytest.raises(tl.TimelineExportError):
        tl.export_timeline(env.conn, link, "md")
    assert not (tmp_path / "elsewhere.md").exists()
    with pytest.raises(tl.TimelineExportError):
        tl.export_timeline(env.conn, tmp_path / "x.txt", "html")


def test_export_is_read_only(env: Env, tmp_path: Path) -> None:
    seed(env)
    before = env.dump("symptom_log", "lab_results", "medications", "audit_log")
    tl.export_timeline(env.conn, tmp_path / "t.md", "md")
    assert env.dump("symptom_log", "lab_results", "medications", "audit_log") == before


def test_existing_file_needs_overwrite(env: Env, tmp_path: Path) -> None:
    dest = tmp_path / "t.csv"
    dest.write_text("keep me")
    with pytest.raises(tl.TimelineExportError):
        tl.export_timeline(env.conn, dest, "csv")
    assert dest.read_text() == "keep me"
    tl.export_timeline(env.conn, dest, "csv", overwrite=True)
    assert dest.read_text().startswith("when,type,entry")
