"""End-to-end flows through the web layer: quick logs, capture -> accept, profile, reminders, appointments, settings."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from webhelpers import Site, build_site, log_item, parse_reply, visible_text

from vitalis.db import repo
from vitalis.services import proposals

# ------------------------------------------------------------------ quick logs and labs as printed


def test_a_lab_is_stored_and_shown_exactly_as_printed(site: Site) -> None:
    resp = site.web.post(
        "/log/lab",
        {
            "analyte": "ALT (SGPT) ",
            "value": "<5",
            "unit": "U/L",
            "range": "7 - 56 U/L",
            "flag": "L",
            "collected": "2027-01-02",
            "lab_name": "City Lab",
        },
    )
    assert resp.status_code == 303
    row = site.rows("lab_results")[0]
    assert (row["analyte_as_printed"], row["value_as_printed"], row["unit_as_printed"]) == ("ALT (SGPT) ", "<5", "U/L")
    assert (row["range_as_printed"], row["flag_as_printed"], row["origin"]) == ("7 - 56 U/L", "L", "user")
    page = site.text("/log")
    assert "<table" in page and "Printed range" in page and "as printed" in page.lower()
    text = visible_text(page)
    assert "ALT (SGPT)" in text and "&lt;5" not in text and "<5" in text and "7 - 56 U/L" in text and "U/L" in text
    table = re.search(r"(?is)<table>\s*<caption>Lab results, as printed.*?</table>", page)
    assert table
    lowered = visible_text(table.group(0)).lower()
    for word in ("abnormal", "too high", "too low", "within range", "out of range", "indicates", "suggests"):
        assert word not in lowered, word


def test_a_lab_without_an_analyte_is_refused_with_a_message_and_nothing_is_stored(site: Site) -> None:
    resp = site.web.post("/log/lab", {"analyte": "", "value": "5"})
    assert resp.status_code in (303, 400)
    assert site.count("lab_results") == 0
    page = site.web.get(resp.headers["location"]).text if resp.status_code == 303 else resp.text
    assert "needs an analyte" in page


QUICK = [
    ("/log/food", {"meal": "lentil curry and 2 rotis", "items": "lentil curry, 2 rotis"}, "diet_log"),
    ("/log/symptom", {"symptom": "sore knee", "severity": "4", "body_site": "left"}, "symptom_log"),
    ("/log/activity", {"activity": "walk", "minutes": "30"}, "activity_log"),
    ("/log/sleep", {"night_of": "2027-01-03", "bed": "23:10", "wake": "07:05", "quality": "3"}, "sleep_log"),
    ("/log/mood", {"mood": "calm", "rating": "4"}, "mood_log"),
    ("/log/measurement", {"kind": "bp", "value": "138/88", "context": "after coffee"}, "measurements"),
    ("/log/lab", {"analyte": "Ferritin", "value": "41", "unit": "ng/mL", "range": "30-400"}, "lab_results"),
]


@pytest.mark.parametrize(("path", "data", "table"), QUICK)
def test_each_quick_log_writes_one_user_row_and_shows_it(
    site: Site, path: str, data: dict[str, str], table: str
) -> None:
    assert site.web.post(path, data).status_code == 303
    assert site.count(table) == 1 and site.rows(table)[0]["origin"] == "user"
    audit = site.db.execute("SELECT actor FROM audit_log WHERE table_name=?", (table,)).fetchone()
    assert audit is not None and audit["actor"] == "user"
    assert site.llm.calls == []
    first_word = next(iter(data.values())).split()[0].strip(",")
    assert first_word.lower() in visible_text(site.text("/log")).lower()


def test_a_quick_log_with_a_bad_number_is_refused_not_guessed(site: Site) -> None:
    resp = site.web.post("/log/symptom", {"symptom": "headache", "severity": "eleven"})
    assert resp.status_code in (303, 400)
    assert site.count("symptom_log") == 0


def test_a_quick_log_that_trips_the_safety_gate_shows_the_fixed_card_and_stays_a_user_row(site: Site) -> None:
    resp = site.web.post("/log/symptom", {"symptom": "crushing chest pain to my jaw, sweating"})
    page = site.web.get(resp.headers["location"]).text if resp.status_code == 303 else resp.text
    assert "This could be an emergency" in page and 'role="alert"' in page
    assert site.llm.calls == []


# ------------------------------------------------------------------ capture -> proposals -> accept


def capture_one(site: Site, text: str = "Headache since lunch.", **fields: str) -> str:
    site.reply(parse_reply([log_item("symptom", "Headache since lunch", symptom_as_stated="Headache", **fields)]))
    resp = site.web.post("/log/capture", {"text": text})
    assert resp.status_code == 303 and resp.headers["location"].startswith("/log/batch/")
    return str(resp.headers["location"])


def test_capture_shows_proposals_with_the_source_quote_and_accept_edit_reject(site: Site) -> None:
    batch = capture_one(site)
    assert site.count("symptom_log") == 0 and site.count("proposals") == 1
    page = site.text(batch)
    assert "<mark>Headache since lunch</mark>" in page and "as stated" in page.lower()
    for label in ("Accept", "Edit", "Reject"):
        assert f">{label}<" in page or f'value="{label}"' in page, label
    assert "Nothing is saved until you accept" in visible_text(page)
    assert site.count("symptom_log") == 0


def test_accepting_writes_a_model_origin_row_with_its_proposal_and_audit(site: Site) -> None:
    batch = capture_one(site)
    pid = site.rows("proposals")[0]["id"]
    resp = site.web.post(f"/proposals/{pid}/accept", {"next": batch})
    assert resp.status_code == 303
    row = site.rows("symptom_log")[0]
    assert row["symptom_as_stated"] == "Headache" and row["origin"] == "llm" and row["origin_proposal_id"] == pid
    assert proposals.unconfirmed_llm_rows(site.db) == 0
    assert site.rows("proposals")[0]["status"] == "accepted"
    assert site.web.post(f"/proposals/{pid}/accept", {"next": batch}).status_code in (303, 409)
    assert site.count("symptom_log") == 1, "a second accept never writes twice"


def test_editing_then_accepting_stores_the_edit_and_marks_it_edited(site: Site) -> None:
    batch = capture_one(site)
    pid = site.rows("proposals")[0]["id"]
    site.web.post(f"/proposals/{pid}/accept", {"next": batch, "edit_symptom_as_stated": "Migraine-like headache"})
    assert site.rows("symptom_log")[0]["symptom_as_stated"] == "Migraine-like headache"
    assert site.rows("proposals")[0]["status"] == "edited"


def test_rejecting_writes_nothing(site: Site) -> None:
    batch = capture_one(site)
    pid = site.rows("proposals")[0]["id"]
    assert site.web.post(f"/proposals/{pid}/reject", {"next": batch}).status_code == 303
    assert site.count("symptom_log") == 0 and site.rows("proposals")[0]["status"] == "rejected"


def test_accept_all_works_for_a_clean_batch_and_is_disabled_and_refused_when_flagged(site: Site) -> None:
    batch = capture_one(site)
    page = site.text(batch)
    assert re.search(r'name="accept-all"|id="accept-all"|accept-all', page) and "disabled" not in re.search(
        r"(?is)<button[^>]*accept-all[^>]*>", page
    ).group(0)  # type: ignore[union-attr]
    batch_id = batch.rsplit("/", 1)[1]
    assert site.web.post(f"/batches/{batch_id}/accept-all", {}).status_code == 303
    assert site.count("symptom_log") == 1

    flagged = proposals.create_proposal(
        site.db,
        5,
        batch_id="flagged1",
        origin="capture",
        kind="symptom",
        payload={"symptom_as_stated": "ache"},
        source_quote="ache",
        flags={"low_confidence": True},
    )
    assert flagged
    fpage = site.text("/log/batch/flagged1")
    assert re.search(r"(?is)<button[^>]*disabled[^>]*>[^<]*Accept all", fpage) or "disabled" in re.search(
        r"(?is)<button[^>]*accept-all[^>]*>", fpage
    ).group(0)  # type: ignore[union-attr]
    assert "flagged" in visible_text(fpage).lower()
    before = site.count("symptom_log")
    resp = site.web.post("/batches/flagged1/accept-all", {})
    assert resp.status_code in (303, 400, 409)
    assert site.count("symptom_log") == before


def test_clarification_questions_show_as_chips_and_a_medicine_needs_its_kind(site: Site) -> None:
    site.reply(parse_reply([], [{"item_index": 0, "field": "", "question": "Which knee is it?"}]))
    resp = site.web.post("/log/capture", {"text": "uh the knee thing"})
    page = site.text(resp.headers["location"]) if resp.status_code == 303 else resp.text
    assert 'class="chip"' in page and "Which knee is it?" in page

    pid = proposals.create_proposal(
        site.db,
        5,
        batch_id="med1",
        origin="intake",
        kind="medication",
        payload={"text": "metformin", "kind": None},
        source_quote="metformin",
    )
    mpage = site.text("/log/batch/med1")
    assert "prescription" in mpage and "supplement" in mpage and "edit_kind" in mpage
    resp = site.web.post(f"/proposals/{pid}/accept", {"next": "/log/batch/med1"})
    assert site.count("medications") == 0, "nothing is guessed"
    assert resp.status_code in (303, 400)
    site.web.post(f"/proposals/{pid}/accept", {"next": "/log/batch/med1", "edit_kind": "prescription"})
    assert site.rows("medications")[0]["kind"] == "prescription"


def test_a_model_failure_keeps_the_text_and_shows_a_fixed_notice(site: Site) -> None:
    site.reply(None)
    resp = site.web.post("/log/capture", {"text": "Headache since lunch."})
    page = visible_text(site.text(resp.headers["location"]) if resp.status_code == 303 else resp.text)
    assert site.count("proposals") == 0 and site.count("captures") == 1
    assert "quick-log" in page.lower() or "log it yourself" in page.lower()


def test_an_empty_or_huge_capture_is_refused(site: Site) -> None:
    assert site.web.post("/log/capture", {"text": "   "}).status_code in (303, 400)
    assert site.web.post("/log/capture", {"text": "x" * 20_001}).status_code in (303, 400, 413)
    assert site.count("captures") == 0 and site.llm.calls == []


# ------------------------------------------------------------------ profile


def test_profile_answers_and_typed_entries_are_saved_as_typed(site: Site) -> None:
    site.web.follow(
        "/profile/answers",
        {
            "display_name": "Sam",
            "region": "IE",
            "pregnancy_status": "not_pregnant",
            "sex": "female",
            "age_band": "65+",
            "adult_confirmed": "1",
        },
    )
    row = repo.get_profile(site.db)
    assert row is not None and (row["region"], row["age_band"], row["adult_confirmed"], row["sex"]) == (
        "IE",
        "65+",
        1,
        "female",
    )
    site.web.post("/profile/goal", {"statement": "walk more"})
    site.web.post("/profile/condition", {"name": "Type 2 Diabetes (told by GP)", "told_by": "yes", "status": "active"})
    site.web.post("/profile/medication", {"name": "Metformin 500mg", "kind": "prescription", "dose": "twice daily"})
    site.web.post("/profile/diet-note", {"kind": "allergy_as_stated", "body": "peanuts"})
    site.web.post("/profile/diet-note", {"kind": "preference", "body": "no time to cook"})
    page = visible_text(site.text("/profile"))
    for typed in (
        "walk more",
        "Type 2 Diabetes (told by GP)",
        "Metformin 500mg",
        "twice daily",
        "peanuts",
        "no time to cook",
    ):
        assert typed in page, typed
    assert "as you typed" in page.lower() or "as typed" in page.lower()


def test_profile_rejects_unknown_vocabulary_without_saving(site: Site) -> None:
    resp = site.web.post(
        "/profile/answers", {"region": "MARS", "pregnancy_status": "maybe", "sex": "?", "age_band": "x"}
    )
    assert resp.status_code in (303, 400)
    row = repo.get_profile(site.db)
    assert row is not None and row["region"] == "UK"


def test_the_pregnancy_question_and_age_band_are_on_the_profile_page(site: Site) -> None:
    page = visible_text(site.text("/profile"))
    assert "pregnan" in page.lower() and "age band" in page.lower() and "18-64" in page


def test_profile_intake_free_text_becomes_proposals_not_records(site: Site) -> None:
    site.reply(
        {"updates": [{"section": "goals", "text": "sleep better", "source_quote": "sleep better"}], "questions": []}
    )
    resp = site.web.post("/profile/intake", {"text": "I want to sleep better."})
    assert resp.status_code == 303
    assert site.count("goals") == 0 and site.count("proposals") == 1
    assert "sleep better" in site.text(resp.headers["location"])


def test_activity_inputs_are_saved_in_the_persons_choices(site: Site) -> None:
    resp = site.web.post(
        "/profile/activity-inputs",
        {
            "equipment": ["bands"],
            "windows": ["morning"],
            "days": ["1", "3"],
            "shift_worker": "1",
            "injuries": "left knee",
        },
    )
    assert resp.status_code == 303
    extras = repo.get_activity_extras(site.db)
    assert extras["shift_worker"] is True and extras["available_days"] == [1, 3] and extras["injuries"] == ["left knee"]


# ------------------------------------------------------------------ reminders and appointments


def test_reminders_are_only_those_the_person_sets(site: Site) -> None:
    assert "No reminders yet" in visible_text(site.text("/reminders"))
    assert (
        site.web.post(
            "/reminders/add", {"title": "Take a walk", "body": "after tea", "when": "2027-01-05T18:00"}
        ).status_code
        == 303
    )
    row = site.rows("reminders")[0]
    assert (row["title"], row["class"], row["origin"], row["tz"]) == (
        "Take a walk",
        "explicit",
        "user",
        "Europe/London",
    )
    assert "Take a walk" in visible_text(site.text("/reminders"))
    site.web.post(f"/reminders/{row['id']}/stop", {})
    assert site.rows("reminders")[0]["active"] == 0
    assert site.web.post("/reminders/add", {"title": "x", "when": "tomorrow-ish"}).status_code in (303, 400)
    assert site.count("reminders") == 1


def test_appointments_and_clinician_questions(site: Site) -> None:
    site.web.post("/appointments/add", {"title": "GP review", "when": "2027-02-01T10:30"})
    appt = site.rows("appointments")[0]
    assert appt["title"] == "GP review" and appt["start_local"] == "2027-02-01T10:30" and appt["origin"] == "user"
    site.web.post(
        "/appointments/question",
        {"text": "Is my ALT result something to ask about?", "appointment_id": str(appt["id"])},
    )
    q = site.rows("clinician_questions")[0]
    assert q["origin"] == "user" and q["appointment_id"] == appt["id"]
    page = visible_text(site.text("/appointments"))
    assert "GP review" in page and "Is my ALT result something to ask about?" in page
    assert site.web.post("/appointments/question", {"text": "x" * 301}).status_code in (303, 400)
    assert site.count("clinician_questions") == 1


# ------------------------------------------------------------------ settings, export, import, forget


def test_quiet_hours_are_validated_saved_and_shown(site: Site) -> None:
    site.web.post("/settings/quiet-hours", {"start": "22:00", "end": "07:00"})
    assert site.config_path.is_file() and "22:00" in site.config_path.read_text()
    assert oct(site.config_path.stat().st_mode & 0o777) == "0o600"
    assert "22:00" in visible_text(site.text("/")) and "07:00" in visible_text(site.text("/settings"))
    resp = site.web.post("/settings/quiet-hours", {"start": "25:00", "end": "07:00"})
    assert resp.status_code in (303, 400) and "25:00" not in site.config_path.read_text()


def test_nudge_budget_label_and_nudge_opt_ins(site: Site) -> None:
    site.web.post("/settings/nudges", {"budget": "2", "show_label": "1", "nudge_log_today": "1"})
    assert repo.get_setting(site.db, "nudge_budget") == 2
    assert repo.get_setting(site.db, "reminder_show_label") is True
    assert repo.get_setting(site.db, "nudge_log_today") is True
    assert repo.get_setting(site.db, "nudge_weekly_summary") in (False, None)
    site.web.post("/settings/nudges", {"budget": "7"})
    assert repo.get_setting(site.db, "nudge_budget") == 2, "the cap of 3 can never be raised"
    site.web.post("/settings/nudges", {"budget": "0"})
    assert repo.get_setting(site.db, "nudge_budget") == 0
    assert repo.get_setting(site.db, "reminder_show_label") is False, "an unticked box turns the label off"


def test_export_downloads_json_and_import_restores_into_a_fresh_site(site: Site, tmp_path: Path) -> None:
    site.web.post("/log/symptom", {"symptom": "sore knee"})
    resp = site.web.post("/settings/export", {})
    assert resp.status_code == 200 and "attachment" in resp.headers["content-disposition"]
    assert resp.headers["cache-control"] == "no-store"
    data = json.loads(resp.content)
    assert "notice" in data and any("sore knee" in json.dumps(r) for r in data["tables"]["symptom_log"])
    other = build_site(tmp_path / "second")
    try:
        other.db.execute("DELETE FROM profile")  # an empty database is the only valid import target
        assert (
            other.web.post(
                "/settings/import", {}, files={"file": ("export.json", resp.content, "application/json")}
            ).status_code
            == 303
        )
        assert "sore knee" in json.dumps([dict(r) for r in other.rows("symptom_log")])
        bad = other.web.post("/settings/import", {}, files={"file": ("x.json", b"not json", "application/json")})
        assert bad.status_code in (303, 400)
    finally:
        other.web.close()
        other.db.close()


def test_forget_everything_needs_the_typed_phrase(site: Site) -> None:
    site.web.post("/log/symptom", {"symptom": "sore knee"})
    for wrong in ("", "forget everything", "FORGET", "FORGET EVERYTHING "):
        resp = site.web.post("/settings/forget", {"phrase": wrong})
        assert resp.status_code in (303, 400), wrong
        assert site.count("symptom_log") == 1, wrong
    page = visible_text(site.text("/settings"))
    assert "FORGET EVERYTHING" in page
    resp = site.web.post("/settings/forget", {"phrase": "FORGET EVERYTHING"})
    assert resp.status_code == 303
    assert site.count("symptom_log") == 0 and site.count("profile") == 0
    assert site.web.get("/").status_code == 200


def test_doctor_page_reports_status_without_health_text(site: Site) -> None:
    site.web.post("/log/symptom", {"symptom": "sore knee"})
    site.web.post("/log/capture", {"text": "should I up my metformin?"})
    text = visible_text(site.text("/doctor"))
    for label in ("Schema version", "Reminder daemon", "Assistant endpoint", "Search", "Safety events"):
        assert label in text, label
    assert "sore knee" not in text and "metformin" not in text
    assert re.search(r"Unconfirmed assistant rows\D*0", text)


def test_summaries_generate_falls_back_to_the_fixed_template_without_a_model_reply(site: Site) -> None:
    site.web.post("/log/symptom", {"symptom": "headache"})
    resp = site.web.post("/summaries/generate", {})
    page = visible_text(resp.text if resp.status_code == 200 else site.text(resp.headers["location"]))
    assert "Symptom entries logged" in page and "1" in page


@pytest.mark.parametrize(
    ("section", "words", "kind"),
    [
        ("diet", "allergic to peanuts", "allergy_as_stated"),
        ("diet", "I have a shellfish allergy", "allergy_as_stated"),
        ("diet", "mostly vegetarian", "note"),
        ("preferences", "no coriander please", "preference"),
    ],
)
def test_intake_offers_allergy_words_as_an_allergy(site: Site, section: str, words: str, kind: str) -> None:
    site.reply({"updates": [{"section": section, "text": words, "source_quote": words}], "questions": []})
    page = site.text(site.web.post("/profile/intake", {"text": words + "."}).headers["location"])
    assert f'value="{kind}" selected' in page
