"""Notification copy is deterministic, generic by default, never says 'take', and passes the copy lint."""

from __future__ import annotations

import re

import pytest

from vitalis.daemon import copy

SHAME = [
    "overdue",
    "failed",
    "behind",
    "lazy",
    "should have",
    "streak broken",
    "you missed",
    "failure",
    "failing",
    "!!",
]
SCORE = ["streak", "streaks", "score", "scores", "points", "leaderboard", "ranking"]
TAKE = re.compile(r"\b(take|takes|taking|took|taken)\b", re.IGNORECASE)


@pytest.mark.parametrize("word", SHAME + SCORE)
def test_lint_rejects_each_banned_word(word: str) -> None:
    assert word in copy.lint(f"Note: {word} today")
    assert word in copy.lint(word.upper())
    with pytest.raises(copy.CopyLintError):
        copy.assert_clean(f"x {word} y")


def test_lint_accepts_plain_text_and_whole_words_only() -> None:
    assert copy.lint("You have a reminder") == []
    assert copy.lint("lazybones, scoreboard") == []
    assert copy.lint("Great!") == []


@pytest.mark.parametrize("name", sorted(copy.TEMPLATES))
def test_no_template_says_take_or_gives_dose_words(name: str) -> None:
    text = copy.TEMPLATES[name]
    assert TAKE.search(text) is None, name
    assert re.search(r"\b(dose|doses|dosage|pill|pills)\b", text, re.IGNORECASE) is None, name
    assert copy.lint(text) == [], name


def test_all_rendered_variants_avoid_take_and_lint() -> None:
    rendered: list[str] = []
    for show in (False, True):
        for quiet in (False, True):
            rendered.extend(copy.reminder("Vitamin D", show_label=show, in_quiet=quiet))
            rendered.extend(copy.digest(["A", "B", "C"], show_label=show, in_quiet=quiet))
        rendered.extend(copy.missed("Vitamin D", show_label=show))
    for kind in copy.NUDGE_KINDS:
        rendered.extend(copy.nudge(kind))
    rendered.extend(copy.zone_prompt("Europe/Berlin"))
    assert rendered
    for text in rendered:
        assert TAKE.search(text) is None, text
        assert copy.lint(text) == [], text


def test_default_reminder_is_generic_and_hides_the_label() -> None:
    title, body = copy.reminder("Metformin 500 mg with lunch")
    assert (title, body) == ("Vitalis", "You have a reminder")
    assert "Metformin" not in title + body


def test_label_is_shown_only_on_opt_in_and_only_as_reminder_label() -> None:
    assert copy.reminder("Vitamin D with breakfast", show_label=True) == (
        "Vitalis",
        "Reminder: Vitamin D with breakfast",
    )


def test_quiet_hours_override_is_marked() -> None:
    _, body = copy.reminder("Vitamin D", show_label=False, in_quiet=True)
    assert body.splitlines()[0] == "You have a reminder"
    assert body.splitlines()[1] == copy.TEMPLATES["quiet_mark"]
    assert "quiet hours" in copy.TEMPLATES["quiet_mark"]


def test_digest_is_generic_by_default_and_lists_labels_on_opt_in() -> None:
    assert copy.digest(["A", "B"]) == ("Vitalis", "You have 2 reminders")
    title, body = copy.digest(["A", "B"], show_label=True)
    assert title == "Vitalis" and body.splitlines() == ["Reminder: A", "Reminder: B"]
    many = copy.digest([f"L{i}" for i in range(14)], show_label=True)[1].splitlines()
    assert len(many) == 11 and many[-1] == "...and 4 more"


def test_missed_copy_has_no_shame_or_time_pressure() -> None:
    assert copy.missed("A") == ("Vitalis", "A reminder was not shown at the time")
    assert copy.missed("A", show_label=True)[1] == "Reminder: A (not shown at the time)"


def test_nudge_copy_is_exact_soft_and_free_of_health_details() -> None:
    assert copy.nudge("log_today") == ("Vitalis", "Want to log today? Only if it suits you.")
    assert copy.nudge("weekly_summary") == ("Vitalis", "Your weekly summary is ready.")
    assert copy.nudge("daily_actions") == ("Vitalis", "Today's actions are ready to look at.")
    with pytest.raises(KeyError):
        copy.nudge("streak_reminder")


def test_no_template_mentions_streaks_scores_or_you_missed() -> None:
    blob = " ".join(copy.TEMPLATES.values()).lower()
    for word in ("streak", "score", "you missed", "overdue", "behind"):
        assert word not in blob


def test_safe_label_cleans_control_characters_and_length() -> None:
    assert copy.safe_label("  Vitamin\n\tD\x00 ") == "Vitamin D"
    assert copy.safe_label("x" * 200).endswith("…") and len(copy.safe_label("x" * 200)) == 80
    assert copy.safe_label("") == ""


def test_label_is_the_users_own_text_and_is_not_linted_or_rewritten() -> None:
    # The user may write anything in their own label (even the word "take"); the app only adds its own fixed words.
    assert copy.reminder("Take the blue one", show_label=True)[1] == "Reminder: Take the blue one"


def test_a_banned_template_is_refused() -> None:
    with pytest.raises(copy.CopyLintError, match="you missed"):
        copy.lint_templates({**copy.TEMPLATES, "bad": "You missed it"})


def test_a_template_with_take_is_refused() -> None:
    with pytest.raises(copy.CopyLintError, match="take"):
        copy.lint_templates({**copy.TEMPLATES, "bad": "Take it now"})


def test_the_shipped_templates_pass_the_import_time_lint() -> None:
    copy.lint_templates(copy.TEMPLATES)
    assert copy.TEMPLATES
