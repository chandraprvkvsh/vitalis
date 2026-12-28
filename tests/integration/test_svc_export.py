"""Export / import round trip, markdown export and forget with the typed phrase."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from svc_helpers import Env, build_env, log_item, parse_reply

from vitalis.db import repo
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask, capture, logs, proposals
from vitalis.services import export as svc_export
from vitalis.services import plans as svc_plans


def populate(env: Env) -> None:
    env.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache"),
                           log_item("symptom", "tired again", symptom_as_stated="tired")]))  # fmt: skip
    out = capture.submit_capture(
        env.conn, "Headache since lunch, tired again.", tasks=env.tasks, now_utc=env.now_utc, tz="UTC"
    )
    proposals.accept(env.conn, out.proposal_ids[0], now_utc=env.now_utc)
    proposals.reject(env.conn, out.proposal_ids[1], now_utc=env.now_utc)
    logs.log_lab_result(
        env.conn, env.now_utc, "UTC", analyte_as_printed="ALT", value_as_printed="34", unit_as_printed="U/L"
    )
    plan = svc_plans.propose_nutrition(env.conn, env.clock)
    assert plan.proposal_id is not None
    proposals.accept(env.conn, plan.proposal_id, now_utc=env.now_utc)
    ask.ask(
        env.conn,
        "should I up my metformin?",
        tasks=env.tasks,
        researcher=FakeResearcher(),
        confirm_query=None,
        now_utc=env.now_utc,
    )


def tables(conn: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    names = [
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    ]
    return {n: [tuple(r) for r in conn.execute(f"SELECT * FROM {n} ORDER BY rowid")] for n in sorted(names)}  # noqa: S608


def test_export_import_round_trip_restores_every_table(env: Env, tmp_path: Path) -> None:
    populate(env)
    path = svc_export.export_json(env.conn, tmp_path / "out" / "export.json", now_utc=env.now_utc)
    assert (os.stat(path).st_mode & 0o777) == 0o600
    data = svc_export.read_export(path)
    assert data["notice"].startswith("This file contains your health information")
    fresh = build_env(tmp_path / "fresh")
    repo.forget_everything(fresh.conn, confirm=repo.FORGET_PHRASE, rotate_event_key=False)
    written = svc_export.import_data(fresh.conn, data, now_utc=env.now_utc)
    assert written > 10
    assert tables(fresh.conn) == tables(env.conn)
    assert repo.llm_rows_without_accepted_proposal(fresh.conn) == {}
    assert proposals.unconfirmed_llm_rows(fresh.conn) == 0
    fresh.conn.close()


def test_import_refuses_a_non_empty_database_a_newer_schema_and_bad_files(env: Env, tmp_path: Path) -> None:
    populate(env)
    data = svc_export.read_export(svc_export.export_json(env.conn, tmp_path / "e.json", now_utc=env.now_utc))
    before = tables(env.conn)
    with pytest.raises(svc_export.ImportRefused):
        svc_export.import_data(env.conn, data, now_utc=env.now_utc)
    for bad in ({**data, "schema_version": 999}, {**data, "tables": {"nope": []}}, {"tables": "x"}, []):
        fresh = build_env(tmp_path / f"f{abs(hash(json.dumps(bad, default=str))) % 10_000}")
        repo.forget_everything(fresh.conn, confirm=repo.FORGET_PHRASE, rotate_event_key=False)
        with pytest.raises(svc_export.ImportRefused):
            svc_export.import_data(fresh.conn, bad, now_utc=env.now_utc)  # type: ignore[arg-type]
        assert sum(len(v) for v in tables(fresh.conn).values()) == 0  # rolled back / untouched
        fresh.conn.close()
    assert tables(env.conn) == before


def test_a_forged_decided_row_cannot_be_imported_without_its_accepted_proposal(env: Env, tmp_path: Path) -> None:
    populate(env)
    data = svc_export.read_export(svc_export.export_json(env.conn, tmp_path / "e.json", now_utc=env.now_utc))
    for row in data["tables"]["proposals"]:
        row["status"] = "rejected"  # the symptom row still points at an accepted-in-the-original proposal
    fresh = build_env(tmp_path / "forged")
    repo.forget_everything(fresh.conn, confirm=repo.FORGET_PHRASE, rotate_event_key=False)
    with pytest.raises(svc_export.ImportRefused):
        svc_export.import_data(fresh.conn, data, now_utc=env.now_utc)
    assert tables(fresh.conn)["symptom_log"] == []
    fresh.conn.close()


def test_markdown_export_has_the_header_and_the_users_words(env: Env, tmp_path: Path) -> None:
    populate(env)
    path = svc_export.export_markdown(env.conn, tmp_path / "e.md", now_utc=env.now_utc)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# ") and "This file contains your health information" in text
    assert "ALT" in text and "34" in text and "Headache" in text and (os.stat(path).st_mode & 0o777) == 0o600


def test_forget_needs_the_exact_phrase_and_then_empties_everything(env: Env, tmp_path: Path) -> None:
    populate(env)
    before = tables(env.conn)
    for bad in ("", "forget everything", "FORGET EVERYTHING ", "yes"):
        with pytest.raises(repo.ConfirmationRequiredError):
            svc_export.forget(env.conn, confirm=bad)
    assert tables(env.conn) == before
    report = svc_export.forget(env.conn, confirm=svc_export.FORGET_PHRASE, backups_dir=tmp_path / "data" / "backups")
    assert report.rows_deleted > 10 and report.vacuumed
    assert sum(len(v) for v in tables(env.conn).values()) == 0
