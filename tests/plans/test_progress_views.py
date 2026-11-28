# ruff: noqa: E501
"""Progress views (phase H16): counts and simple series only, no judgement, no scores, no streaks, no interpretation."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pytest
from adapt_helpers import BANNED, TODAY
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from progress_helpers import MONDAY, busy, event, inputs, lab, week

from vitalis.db.plan_repo import ADAPTATION_REASON_CODES, ADAPTATIONS
from vitalis.plans import adapt, progress
from vitalis.safety.output_lint import scan_text

DATA = Path(__file__).parent / "data"
SETTINGS = settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def section(view: progress.ProgressView, key: str) -> progress.Section:
    return next(s for s in view.sections if s.key == key)


def test_sections_are_the_agreed_set_in_order() -> None:
    assert [s.key for s in progress.build_progress(busy()).sections] == ["activity", "sleep", "energy", "symptoms", "adherence", "labs"]


def test_activity_minutes_planned_vs_done_are_plain_counts_oldest_first() -> None:
    s = section(progress.build_progress(busy()), "activity")
    assert s.table.headers == ("Week starting", "Minutes planned", "Minutes logged")
    assert [r[1:] for r in s.table.rows] == [("60", "45"), ("60", "30"), ("50", "50"), ("50", "20")]
    assert s.table.rows[0][0] == (MONDAY - timedelta(days=21)).isoformat()
    assert s.chart is not None and [name for name, _ in s.chart.series] == ["Minutes planned", "Minutes logged"]
    assert s.chart.series[1][1] == (45, 30, 50, 20)


def test_a_week_with_no_plan_shows_a_dash_for_planned_minutes() -> None:
    s = section(progress.build_progress(inputs(week(1, logged_minutes=30), week(0, logged_minutes=10))), "activity")
    assert [r[1] for r in s.table.rows] == ["-", "-"]
    assert s.chart is not None and [n for n, _ in s.chart.series] == ["Minutes logged"]


def test_sleep_energy_and_symptom_sections_are_counts() -> None:
    v = progress.build_progress(busy())
    assert [r[1] for r in section(v, "sleep").table.rows] == ["5", "6", "7", "2"]
    assert [r[1] for r in section(v, "energy").table.rows] == ["2", "3", "4", "1"]
    assert [r[1] for r in section(v, "symptoms").table.rows] == ["0", "1", "2", "0"]
    assert section(v, "symptoms").table.headers[1] == "Symptom entries"


def test_adherence_shows_only_weeks_with_a_snapshot_as_counts() -> None:
    s = section(progress.build_progress(busy()), "adherence")
    assert len(s.table.rows) == 3
    assert s.table.headers[1:] == ("Plan items ticked", "Plan items skipped", "Plan items in total", "Sessions marked done", "Sessions planned")
    assert s.table.rows[0][1:] == ("4", "1", "6", "3", "4")


def test_no_percentages_ratios_or_derived_scores_anywhere() -> None:
    for text in progress.all_strings(progress.build_progress(busy())):
        assert "%" not in text and not re.search(r"\d\s*/\s*\d", text) and not re.search(r"\b(?:ratio|average)\b", text, re.I), text


def test_labs_are_shown_exactly_as_printed_with_the_printed_range_and_nothing_else() -> None:
    s = section(progress.build_progress(inputs(week(0), labs=(lab("Ferritin", "12", "ug/L", "15 - 150"),))), "labs")
    assert s.table.headers == ("Test", "Value as printed", "Unit as printed", "Range as printed", "Date")
    assert s.table.rows == (("Ferritin", "12", "ug/L", "15 - 150", s.table.rows[0][4]),)
    assert s.chart is None, "no lab chart, so no direction of travel is implied"


def test_a_lab_with_no_printed_range_says_none_printed_and_no_arrows_exist() -> None:
    s = section(progress.build_progress(inputs(week(0), labs=(lab("X", "7", None, None),))), "labs")
    assert s.table.rows[0][2:4] == ("none printed", "none printed")
    labs = section(progress.build_progress(busy()), "labs")
    for text in (labs.heading, labs.note, labs.table.caption, *labs.table.headers):
        assert not re.search(r"[↑↓↗↘▲▼⬆⬇]|\b(?:high|low|up|down|rising|falling|flag)\b", text, re.I), text


def test_no_weight_calorie_or_target_rows_exist() -> None:
    for text in progress.all_strings(progress.build_progress(busy())):
        assert not re.search(r"\b(?:weight|calor\w*|kcal|bmi|target|goal)\b", text, re.I), text


def test_adaptation_history_uses_the_fixed_sentence_newest_first() -> None:
    v = progress.build_progress(busy())
    assert [h.text for h in v.history] == [
        adapt.history_text("frozen", "symptom_recent"),
        adapt.history_text("reduce_offered", "poor_sleep"),
        adapt.history_text("hold", "low_energy"),
    ]
    assert v.history[0].day == (TODAY - timedelta(days=1)).isoformat()
    assert "We held your plan this week because you noted low energy." in [h.text for h in v.history]


def test_unknown_history_codes_render_the_fixed_unknown_text_never_the_code() -> None:
    v = progress.build_progress(inputs(week(0), adaptations=(event(1, "hold", "<script>"),)))
    assert [h.text for h in v.history] == [adapt.UNKNOWN_REASON_TEXT]


def test_with_plan_off_plan_sections_and_history_are_left_out() -> None:
    v = progress.build_progress(inputs(week(0, logged_minutes=5), adaptations=(event(1, "hold", "low_energy"),), show_plan=False))
    assert [s.key for s in v.sections] == ["sleep", "energy", "symptoms", "labs"] and v.history == ()


def test_empty_sections_say_so_in_fixed_words() -> None:
    v = progress.build_progress(inputs())
    assert all(s.empty for s in v.sections) and v.history == ()
    assert progress.NOTHING_YET in progress.all_strings(v)


def test_week_cap_keeps_the_latest_weeks() -> None:
    v = progress.build_progress(inputs(*[week(i, sleep_nights=i) for i in range(12, -1, -1)]))
    assert len(section(v, "sleep").table.rows) == progress.MAX_WEEKS


@pytest.mark.parametrize("text", progress.FIXED_STRINGS)
def test_fixed_strings_pass_lint_and_the_independent_word_list(text: str) -> None:
    assert not scan_text(text, "ask"), text
    assert not BANNED.search(text), text
    assert not progress.banned_words(text), text


@pytest.mark.parametrize(
    "text",
    ["You are on track", "behind this week", "a 5 day streak", "your score", "goal met", "this is a diagnosis", "you are lazy", "you failed", "good job", "not bad", "weight went up", "you missed a day"],
)
def test_the_copy_lint_catches_each_banned_word(text: str) -> None:
    assert progress.banned_words(text), text
    assert progress.safe_text(text) == progress.NEUTRAL_TEXT


def test_the_copy_lint_does_not_flag_ordinary_neutral_copy() -> None:
    for text in ("Minutes logged", "Week starting", "Nights logged", "We held your plan this week because you noted low energy."):
        assert progress.banned_words(text) == () and progress.safe_text(text) == text


def test_golden_busy_view() -> None:
    assert (DATA / "golden_progress_busy.txt").read_text(encoding="utf-8") == progress.render_progress(progress.build_progress(busy()))


def test_golden_empty_view() -> None:
    assert (DATA / "golden_progress_empty.txt").read_text(encoding="utf-8") == progress.render_progress(progress.build_progress(inputs()))


counts = st.integers(0, 10_000)
week_strategy = st.builds(
    lambda i, pm, lm, ad, sn, en, sy, tot, tk, sk, sp, sd, snap: week(i, planned_minutes=pm, logged_minutes=lm, activity_days=ad, sleep_nights=sn, energy_entries=en, symptom_entries=sy, items_total=tot + tk + sk, items_ticked=tk, items_skipped=sk, sessions_planned=sp, sessions_done=min(sd, sp), has_snapshot=snap),
    st.integers(0, 20), st.none() | counts, counts, st.integers(0, 7), st.integers(0, 7), counts, counts, counts, st.integers(0, 50), st.integers(0, 50), st.integers(0, 7), st.integers(0, 7), st.booleans(),
)  # fmt: skip
events_strategy = st.lists(st.builds(event, st.integers(0, 400), st.sampled_from([*sorted(ADAPTATIONS), "bogus"]), st.sampled_from([*sorted(ADAPTATION_REASON_CODES), "<b>x</b>", "streak"])), max_size=8)
lab_strategy = st.lists(st.builds(lambda n, v, u, r: lab(n, v, u, r), st.text(max_size=12), st.text(max_size=8), st.none() | st.text(max_size=6), st.none() | st.text(max_size=12)), max_size=4)


@SETTINGS
@given(st.lists(week_strategy, max_size=10, unique_by=lambda w: w.week_start), events_strategy, st.booleans())
def test_no_banned_word_in_any_rendered_progress_string(weeks_, events, show_plan) -> None:
    view = progress.build_progress(inputs(*weeks_, adaptations=tuple(events), show_plan=show_plan))
    for text in progress.all_strings(view):
        assert not BANNED.search(text), text
        assert not scan_text(text, "ask"), text
    rendered = progress.render_progress(view)
    assert not BANNED.search(rendered), rendered


@SETTINGS
@given(lab_strategy)
def test_lab_cells_are_the_persons_text_verbatim_and_everything_else_is_still_clean(labs) -> None:
    view = progress.build_progress(inputs(week(0), labs=tuple(labs)))
    rows = section(view, "labs").table.rows
    assert len(rows) == len(labs)
    for row, item in zip(rows, labs, strict=True):
        assert row[0] == item.analyte and row[1] == item.value
    for heading in (section(view, "labs").heading, section(view, "labs").note, *section(view, "labs").table.headers):
        assert not BANNED.search(heading), heading


@SETTINGS
@given(st.lists(week_strategy, max_size=10, unique_by=lambda w: w.week_start))
def test_every_table_cell_outside_labs_is_a_plain_integer_date_or_dash(weeks_) -> None:
    view = progress.build_progress(inputs(*weeks_))
    for s in view.sections:
        if s.key == "labs":
            continue
        for row in s.table.rows:
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[0])
            assert all(re.fullmatch(r"\d+|-", cell) for cell in row[1:]), row
