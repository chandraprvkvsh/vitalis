"""Progress views (ADDENDUM-1 section 11, phase H16): counts and simple series computed by code, with no judgement.

What is shown: activity minutes planned and logged per week, nights logged, energy entries, symptom entries (counts
only, never the words), plan items ticked or skipped, and the history of plan adjustments in fixed sentences. Labs are
listed exactly as printed with the printed range.

What is never shown: scores, streaks, percentages, ratios, averages, targets, comparisons, words that judge ("on track",
"behind", "good", "bad", "goal met"), weight, calories, or any reading of a lab result (no arrows, colours or
chart).
Every fixed string passes `safe_text`: a hit on the banned list is replaced by `NEUTRAL_TEXT` instead of being shown.
The only text that is not fixed is what the person typed (lab cells), which is shown verbatim and escaped by the page.

This module is pure: it takes `ProgressInputs` (built by `services/progress.py`) and returns `ProgressView`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from vitalis.plans import adapt
from vitalis.safety.output_lint import scan_text

__all__ = [
    "FIXED_STRINGS",
    "MAX_WEEKS",
    "NEUTRAL_TEXT",
    "NOTHING_YET",
    "AdaptationEvent",
    "Chart",
    "HistoryLine",
    "LabRow",
    "ProgressInputs",
    "ProgressView",
    "Section",
    "Table",
    "WeekCounts",
    "all_strings",
    "banned_words",
    "build_progress",
    "render_progress",
    "safe_text",
]

MAX_WEEKS = 8
NOTHING_YET = "Nothing to show yet."
NO_ADJUSTMENTS = "No adjustments yet."
NEUTRAL_TEXT = "Not shown."
DASH = "-"
NONE_PRINTED = "none printed"

BANNED = re.compile(
    r"\b(?:diagnos\w*|on track|off track|"
    r"behind|ahead|streaks?|"
    r"scores?|scoring|goals? met|goals? reached|"
    r"lazy|laziness|fail\w*|missed|slack\w*|guilt\w*|shame\w*|ashamed|weak|pathetic|excuses?|give up|"
    r"good|bad|great|well done|keep it up|improv\w*|worse|worst|better|best|healthy|unhealthy|normal|abnormal|"
    r"poor|success\w*|congrat\w*|proud|perfect|winning|points?|grade|rank\w*|"
    r"calor\w*|kcal|bmi|weights?|should|must|need to)\b",
    re.I,
)
"""Words and phrases that never appear in a progress or adaptation string (a test keeps an independent copy)."""


def banned_words(text: str) -> tuple[str, ...]:
    """The banned words found in `text`, plus 'lint' if the safety output lint rejects it."""
    found = [m.group(0).lower() for m in BANNED.finditer(text)]
    if scan_text(text, "ask"):
        found.append("lint")
    return tuple(found)


def safe_text(text: str) -> str:
    """`text` unless it holds a banned word, in which case a neutral placeholder: a bad string never reaches a page."""
    hits = banned_words(text)
    if hits:
        return NEUTRAL_TEXT
    return text


def _cell(text: str) -> str:
    return safe_text(text)


# --------------------------------------------------------------------------- fixed copy (clinician review owed)

SECTIONS: dict[str, tuple[str, str, str]] = {
    "activity": (
        "Activity minutes by week",
        "Minutes planned and minutes logged, by week",
        "Minutes planned are the amount in your accepted plan that week. Minutes logged are the ones you entered.",
    ),
    "sleep": ("Sleep nights logged", "Nights logged, by week", "The number of nights you logged each week."),
    "energy": (
        "Energy entries",
        "Energy entries, by week",
        "The number of energy ratings you entered each week.",
    ),
    "symptoms": (
        "Symptom entries",
        "Symptom entries, by week",
        "Counts only. Nothing here describes what the entries mean.",
    ),
    "adherence": (
        "Plan items you ticked or skipped",
        "Plan items and sessions, by week",
        "Counts of what you chose on plan items. Items you left alone are not counted.",
    ),
    "labs": (
        "Lab results as printed",
        "Lab results exactly as printed on the report",
        "Shown exactly as printed, with the printed range. This app does not interpret them.",
    ),
}
HISTORY_HEADING = "When your plan was adjusted"
HISTORY_CAPTION = "Adjustments to your plan, newest first"
HISTORY_COLUMNS = ("Date", "What happened")
WEEK_HEADER = "Week starting"
HEADERS: dict[str, tuple[str, ...]] = {
    "activity": (WEEK_HEADER, "Minutes planned", "Minutes logged"),
    "sleep": (WEEK_HEADER, "Nights logged"),
    "energy": (WEEK_HEADER, "Energy entries"),
    "symptoms": (WEEK_HEADER, "Symptom entries"),
    "adherence": (
        WEEK_HEADER, "Plan items ticked", "Plan items skipped", "Plan items in total", "Sessions marked done",
        "Sessions planned",
    ),
    "labs": ("Test", "Value as printed", "Unit as printed", "Range as printed", "Date"),
}  # fmt: skip
SERIES_PLANNED = "Minutes planned"
SERIES_LOGGED = "Minutes logged"

FIXED_STRINGS: tuple[str, ...] = (
    NOTHING_YET,
    NO_ADJUSTMENTS,
    NEUTRAL_TEXT,
    HISTORY_HEADING,
    HISTORY_CAPTION,
    *HISTORY_COLUMNS,
    *(t for triple in SECTIONS.values() for t in triple),
    *(h for headers in HEADERS.values() for h in headers),
)
"""Every fixed string this module can show; a test lints and scans them all."""

# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class WeekCounts:
    """Plain counts for one Monday-to-Sunday week."""

    week_start: date
    planned_minutes: int | None
    """The weekly minutes of the accepted level in force that week; None before any plan."""
    logged_minutes: int
    activity_days: int
    sleep_nights: int
    energy_entries: int
    symptom_entries: int
    items_total: int
    items_ticked: int
    items_skipped: int
    sessions_planned: int
    sessions_done: int
    has_snapshot: bool


@dataclass(frozen=True)
class AdaptationEvent:
    day: date
    adaptation: str
    reason_code: str


@dataclass(frozen=True)
class LabRow:
    """A lab line as printed. The printed flag is deliberately not carried here."""

    analyte: str
    value: str
    unit: str | None
    range_printed: str | None
    date_text: str


@dataclass(frozen=True)
class ProgressInputs:
    today: date
    weeks: tuple[WeekCounts, ...] = ()
    adaptations: tuple[AdaptationEvent, ...] = ()
    labs: tuple[LabRow, ...] = ()
    show_plan: bool = True
    """False when plan features are off (a possible minor, or no confirmed adult): plan parts are left out."""


# --------------------------------------------------------------------------- views


@dataclass(frozen=True)
class Table:
    caption: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Chart:
    """Whole numbers only. `None` marks a week with no value; the page leaves a gap there."""

    title: str
    labels: tuple[str, ...]
    series: tuple[tuple[str, tuple[int | None, ...]], ...]


@dataclass(frozen=True)
class Section:
    key: str
    heading: str
    note: str
    table: Table
    chart: Chart | None
    empty: bool


@dataclass(frozen=True)
class HistoryLine:
    day: str
    text: str


@dataclass(frozen=True)
class ProgressView:
    sections: tuple[Section, ...]
    history: tuple[HistoryLine, ...]
    show_plan: bool = True


# --------------------------------------------------------------------------- building


def _num(value: int) -> str:
    return str(int(value))


def _section(key: str, rows: Sequence[tuple[str, ...]], chart: Chart | None, empty: bool) -> Section:
    heading, caption, note = SECTIONS[key]
    table = Table(safe_text(caption), tuple(safe_text(h) for h in HEADERS[key]), tuple(rows))
    return Section(key, safe_text(heading), safe_text(note), table, chart, empty)


def _week_section(key: str, weeks: tuple[WeekCounts, ...], pick: str, title: str) -> Section:
    values = tuple(int(getattr(w, pick)) for w in weeks)
    rows = [(w.week_start.isoformat(), _num(v)) for w, v in zip(weeks, values, strict=True)]
    chart = Chart(
        safe_text(title), tuple(w.week_start.isoformat() for w in weeks), ((safe_text(HEADERS[key][1]), values),)
    )
    return _section(key, rows, chart if weeks else None, not any(values))


def _activity_section(weeks: tuple[WeekCounts, ...]) -> Section:
    rows = [
        (
            w.week_start.isoformat(),
            DASH if w.planned_minutes is None else _num(w.planned_minutes),
            _num(w.logged_minutes),
        )
        for w in weeks
    ]
    planned = tuple(w.planned_minutes for w in weeks)
    logged = tuple(w.logged_minutes for w in weeks)
    series: list[tuple[str, tuple[int | None, ...]]] = []
    if any(p is not None for p in planned):
        series.append((safe_text(SERIES_PLANNED), planned))
    series.append((safe_text(SERIES_LOGGED), logged))
    chart = Chart(safe_text(SECTIONS["activity"][1]), tuple(w.week_start.isoformat() for w in weeks), tuple(series))
    empty = not any(logged) and not any(p for p in planned)
    return _section("activity", rows, chart if weeks else None, empty)


def _adherence_section(weeks: tuple[WeekCounts, ...]) -> Section:
    shown = [w for w in weeks if w.has_snapshot]
    rows = [
        (w.week_start.isoformat(), _num(w.items_ticked), _num(w.items_skipped), _num(w.items_total),
         _num(w.sessions_done), _num(w.sessions_planned))
        for w in shown
    ]  # fmt: skip
    return _section("adherence", rows, None, not shown)


def _labs_section(labs: tuple[LabRow, ...]) -> Section:
    rows = [(x.analyte, x.value, x.unit or NONE_PRINTED, x.range_printed or NONE_PRINTED, x.date_text) for x in labs]
    return _section("labs", rows, None, not labs)


def _history(events: Iterable[AdaptationEvent]) -> tuple[HistoryLine, ...]:
    ordered = sorted(events, key=lambda e: e.day, reverse=True)
    return tuple(
        HistoryLine(e.day.isoformat(), safe_text(adapt.history_text(e.adaptation, e.reason_code))) for e in ordered
    )


def build_progress(inputs: ProgressInputs) -> ProgressView:
    """The views for the Trends page. Counts as given; nothing is rated, compared or summed into a score."""
    weeks = tuple(sorted(inputs.weeks, key=lambda w: w.week_start))[-MAX_WEEKS:]
    sections: list[Section] = []
    if inputs.show_plan:
        sections.append(_activity_section(weeks))
    sections.append(_week_section("sleep", weeks, "sleep_nights", SECTIONS["sleep"][1]))
    sections.append(_week_section("energy", weeks, "energy_entries", SECTIONS["energy"][1]))
    sections.append(_week_section("symptoms", weeks, "symptom_entries", SECTIONS["symptoms"][1]))
    if inputs.show_plan:
        sections.append(_adherence_section(weeks))
    sections.append(_labs_section(inputs.labs))
    history = _history(inputs.adaptations) if inputs.show_plan else ()
    return ProgressView(tuple(sections), history, inputs.show_plan)


def all_strings(view: ProgressView) -> list[str]:
    """Every string a page can show from this view, except lab cells (the person's own printed text)."""
    out: list[str] = []
    for s in view.sections:
        out += [s.heading, s.note, s.table.caption, *s.table.headers]
        if s.empty:
            out.append(NOTHING_YET)
        if s.key != "labs":
            out += [cell for row in s.table.rows for cell in row]
        if s.chart is not None:
            out += [s.chart.title, *s.chart.labels, *(name for name, _ in s.chart.series)]
    out += [HISTORY_HEADING, HISTORY_CAPTION, *HISTORY_COLUMNS]
    for h in view.history:
        out += [h.day, h.text]
    if not view.history:
        out.append(NO_ADJUSTMENTS)
    return out


def render_progress(view: ProgressView) -> str:
    """Plain text of a view (golden files). Fixed strings pass `_cell`; lab cells are the person's text, verbatim."""
    lines: list[str] = ["Progress"]
    for s in view.sections:
        lines += ["", f"== {_cell(s.heading)} ==", _cell(s.note)]
        if s.empty:
            lines.append(_cell(NOTHING_YET))
            continue
        lines.append(_cell(s.table.caption))
        lines.append(" | ".join(_cell(h) for h in s.table.headers))
        verbatim = s.key == "labs"
        for row in s.table.rows:
            lines.append(" | ".join(row if verbatim else tuple(_cell(c) for c in row)))
    lines += ["", f"== {_cell(HISTORY_HEADING)} =="]
    if not view.history:
        lines.append(_cell(NO_ADJUSTMENTS))
    lines += [f"{h.day}: {_cell(h.text)}" for h in view.history]
    return "\n".join(lines) + "\n"
