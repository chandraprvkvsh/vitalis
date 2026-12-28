"""Wave 28: the assistant's voice/typed log path now sends structured fields (assistant agent/log_intent.py).
These are the exact field sets it produces for the acceptance sentences; each must land in the right columns.
Before wave 28 a meal arrived as meal='breakfast' + items='for breakfast I had two idlis and sambar', a mood with a
rating arrived as words only, and sleep arrived with no night_of (refused)."""

from __future__ import annotations

from webhelpers import Site


def test_meal_lands_as_text_items_slot_and_time(site: Site) -> None:
    data = {
        "meal": "two idlis and sambar",
        "items": "two idlis, sambar",
        "slot": "breakfast",
        "when": "2027-01-03T08:00",
    }
    assert site.web.post("/log/food", data).status_code == 303
    row = site.rows("diet_log")[0]
    assert (row["meal_text"], row["meal_slot"], row["eaten_local"]) == (
        "two idlis and sambar",
        "breakfast",
        "2027-01-03T08:00",
    )
    items = [r["item_as_stated"] for r in site.db.execute("SELECT item_as_stated FROM diet_items ORDER BY id")]
    assert items == ["two idlis", "sambar"]


def test_brunch_maps_to_a_slot_vitalis_accepts(site: Site) -> None:
    assert (
        site.web.post("/log/food", {"meal": "eggs and toast", "items": "eggs, toast", "slot": "other"}).status_code
        == 303
    )
    assert site.rows("diet_log")[0]["meal_slot"] == "other"


def test_mood_lands_with_words_rating_and_notes(site: Site) -> None:
    data = {"mood": "focused", "rating": "4", "notes": "feeling focused, 4 out of 5"}
    assert site.web.post("/log/mood", data).status_code == 303
    row = site.rows("mood_log")[0]
    assert (row["mood_as_stated"], row["rating"], row["notes"]) == ("focused", 4, "feeling focused, 4 out of 5")


def test_sleep_lands_with_night_quality_bed_and_wake(site: Site) -> None:
    data = {
        "night_of": "2027-01-02",
        "quality": "2",
        "bed": "01:00",
        "wake": "08:00",
        "notes": "slept badly, maybe 5 hours",
    }
    assert site.web.post("/log/sleep", data).status_code == 303
    row = site.rows("sleep_log")[0]
    assert (row["night_of"], row["quality"], row["bed_local"], row["wake_local"]) == ("2027-01-02", 2, "01:00", "08:00")


def test_sleep_without_night_of_is_refused(site: Site) -> None:
    """Why the assistant now always sends night_of: the old notes-only sleep log never saved."""
    resp = site.web.post("/log/sleep", {"notes": "I slept 7 hours"})
    assert resp.status_code in (303, 400)
    assert site.count("sleep_log") == 0
