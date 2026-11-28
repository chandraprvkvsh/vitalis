"""PlanContext: what the plan engine may know about the person (ADDENDUM-1 section 4, phase H12).

Every field is a `Known` with an explicit state: `provided`, `unknown` (never asked or never logged), `declined`
(the person chose not to say) or `none_stated` (the person said there is none). Nothing is inferred: an empty
conditions table is `unknown`, not "no conditions"; a medicine never implies a condition; a missing activity log is
`unknown`, not zero minutes. Free text is carried as the person wrote it; code (gates.py) decides what it means.

`build_context` only reads. It never writes, never calls a model and never touches the network.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from statistics import median_low
from typing import Generic, Literal, TypeVar

from vitalis.db import sticky
from vitalis.interfaces import Clock
from vitalis.safety import redflags
from vitalis.safety.normalize import tokenize

__all__ = [
    "FIELD_NAMES",
    "PREGNANCY_INTAKE_VALUES",
    "ConditionEntry",
    "Flags",
    "Known",
    "MedicationEntry",
    "PlanContext",
    "SleepPattern",
    "build_context",
    "is_none_phrase",
    "normalise_pregnancy_intake",
    "pregnancy_intake_kind",
]

T = TypeVar("T")
FieldState = Literal["provided", "unknown", "declined", "none_stated"]

ED_EVENT_DAYS = 30
"""Kept for callers; an ED event no longer lapses (red-team finding 3): it holds until the Settings action clears it."""
MINOR_EVENT_DAYS = 30
SYMPTOM_DAYS = 7
SLEEP_DAYS = 14
SLEEP_MIN_NIGHTS = 3
ACTIVITY_WEEKS = 3
MINOR_PAUSE_REASON = "possible_minor"

_NONE_FILLER = frozenset(
    [
        "i",
        "have",
        "take",
        "taking",
        "am",
        "on",
        "currently",
        "any",
        "known",
        "at",
        "present",
        "right",
        "now",
        "the",
        "moment",
        "to",
        "of",
        "food",
        "medical",
        "health",
        "regular",
        "prescription",
        "prescribed",
    ]
)
_NONE_PHRASES = frozenset(
    {
        "none", "no", "nope", "nil", "n a", "na", "nothing", "no conditions", "no allergies", "no allergy",
        "no medications", "no medication", "no meds", "nka", "nkda", "nkfa", "healthy", "none all", "not applicable",
        "no conditions no medications",
    }
)  # fmt: skip
PREGNANCY_INTAKE_VALUES: tuple[str, ...] = ("pregnant", "breastfeeding", "planning", "none", "prefer_not", "unknown")
"""The explicit pregnancy intake answers. `unknown` is "never answered" and makes the plan ask first (gates.py)."""
_PREGNANCY_NONE = frozenset({"none", "not pregnant", "no", "not applicable"})
_PREGNANCY_DECLINED = frozenset({"prefer not", "prefer not to say", "declined"})
_PREGNANCY_ALIASES = {"trying": "planning", "planning": "planning", "pregnant": "pregnant", "postpartum": "postpartum",
                      "breastfeeding": "breastfeeding", "breast feeding": "breastfeeding"}  # fmt: skip
_TIME = re.compile(r"(?:^|T|\s)(\d{1,2}):(\d{2})")
_PAIN_WORDS = frozenset(
    [
        "pain",
        "painful",
        "pains",
        "aching",
        "ache",
        "aches",
        "sore",
        "soreness",
        "hurt",
        "hurts",
        "hurting",
        "sprain",
        "sprained",
        "strain",
        "strained",
        "injury",
        "injured",
        "stiff",
        "stiffness",
        "throbbing",
    ]
)


@dataclass(frozen=True)
class Known(Generic[T]):
    state: FieldState
    value: T | None = None

    @classmethod
    def provided(cls, value: T) -> Known[T]:
        return cls("provided", value)

    @classmethod
    def unknown(cls) -> Known[T]:
        return cls("unknown")

    @classmethod
    def declined(cls) -> Known[T]:
        return cls("declined")

    @classmethod
    def none_stated(cls) -> Known[T]:
        return cls("none_stated")

    @property
    def is_known(self) -> bool:
        return self.state == "provided"


SYMPTOM_WORDS = frozenset(
    {
        *_PAIN_WORDS,
        "dizzy", "dizziness", "lightheaded", "faint", "fainted", "fainting", "blackout", "palpitations",
        "breathless", "breathlessness", "nauseous", "numbness",
        "confused", "confusion", "headache", "headaches", "migraine", "vomiting",
        "sweaty", "sweating", "shaky", "clammy",
    }
)  # fmt: skip
"""Pain, chest, dizzy and faint wording scanned in every log channel (and the red-flag detector on top)."""
_SYMPTOM_PAIRS = frozenset({("passed", "out"), ("blacked", "out"), ("short", "breath"), ("chest", "tight"),
                            ("chest", "tightness"), ("chest", "pressure"), ("chest", "heavy"), ("chest", "discomfort"),
                            ("chest", "squeezing"), ("light", "headed"), ("cant", "breathe"), ("hard", "breathe")})  # fmt: skip  # noqa: E501
BP_CRISIS = (180, 110)
"""A blood pressure at or above either figure counts as a symptom-level reading in a log (systolic, diastolic)."""


def symptom_text_hit(text: str) -> bool:
    """True when the text mentions pain, chest trouble, dizziness or fainting, or the red-flag detector fires."""
    if not isinstance(text, str) or not text.strip():
        return False
    tokens = tokenize(text)
    if SYMPTOM_WORDS & set(tokens) or any(pair in _SYMPTOM_PAIRS for pair in pairwise(tokens)):
        return True
    return bool(redflags.detect(text[:20_000]).hits)


@dataclass(frozen=True)
class ConditionEntry:
    text: str
    status: Literal["active", "unsure"] = "active"


@dataclass(frozen=True)
class MedicationEntry:
    text: str
    kind: str = "prescription"


@dataclass(frozen=True)
class SleepPattern:
    nights: int
    median_wake: str | None
    median_bed: str | None


@dataclass(frozen=True)
class Flags:
    ed_caution_active: bool = False
    ed_risk_event_recent: bool = False
    minor_signal: bool = False
    llm_paused_reason: str | None = None
    recent_pain_entries: int = 0
    recent_symptom_entries: int = 0


def _unknown() -> Known[tuple[str, ...]]:
    return Known.unknown()


@dataclass(frozen=True)
class PlanContext:
    adult_confirmed: Known[bool] = field(default_factory=Known.unknown)
    age_band: Known[str] = field(default_factory=Known.unknown)
    region: Known[str] = field(default_factory=Known.unknown)
    pregnancy_status: Known[str] = field(default_factory=Known.unknown)
    """The pregnancy intake answer: provided (pregnant, breastfeeding, planning, postpartum), none_stated, declined,
    or unknown (never answered)."""
    sex: Known[str] = field(default_factory=Known.unknown)
    """Optional (`profile.sex` if that column exists). Only `male` skips the pregnancy question."""
    goals: Known[tuple[str, ...]] = field(default_factory=_unknown)
    conditions: Known[tuple[ConditionEntry, ...]] = field(default_factory=Known.unknown)
    medications: Known[tuple[MedicationEntry, ...]] = field(default_factory=Known.unknown)
    allergies: Known[tuple[str, ...]] = field(default_factory=_unknown)
    restrictions: Known[tuple[str, ...]] = field(default_factory=_unknown)
    preferences: Known[tuple[str, ...]] = field(default_factory=_unknown)
    activity_baseline_min_per_week: Known[int] = field(default_factory=Known.unknown)
    schedule: Known[str] = field(default_factory=Known.unknown)
    sleep_pattern: Known[SleepPattern] = field(default_factory=Known.unknown)
    other_text: tuple[str, ...] = ()
    """Free text the person wrote elsewhere (other and care-team sections, general diet notes). Gates scan it."""
    ed_history_texts: tuple[str, ...] = ()
    """Conditions the person stated that are past, resolved or deleted. Only the eating-disorder gate reads them."""
    flags: Flags = field(default_factory=Flags)

    @classmethod
    def empty(cls) -> PlanContext:
        return cls()

    def unknown_fields(self) -> tuple[str, ...]:
        return tuple(name for name in FIELD_NAMES if getattr(self, name).state == "unknown")


FIELD_NAMES: tuple[str, ...] = tuple(
    f.name for f in fields(PlanContext) if f.name not in ("other_text", "flags", "sex", "ed_history_texts")
)


def normalise_pregnancy_intake(raw: object) -> Known[str]:
    """Map a stored or typed pregnancy answer to the intake vocabulary.

    `not_set`, empty, `unknown` and any value we do not recognise are `unknown` (never a silent "no"). `none` and the
    stored `not_pregnant` are `none_stated`; `prefer_not` is `declined`; `trying` is `planning`.
    """
    if not isinstance(raw, str):
        return Known.unknown()
    key = " ".join(re.split(r"[\s_\-]+", raw.strip().lower())).strip()
    if key in _PREGNANCY_DECLINED:
        return Known.declined()
    if key in _PREGNANCY_NONE:
        return Known.none_stated()
    alias = _PREGNANCY_ALIASES.get(key)
    return Known.provided(alias) if alias else Known.unknown()


def pregnancy_intake_kind(known: Known[str]) -> Literal["signal", "none", "declined", "unknown"]:
    """What a pregnancy Known means for the gates. Anything unrecognised is `unknown`, never `none`."""
    if known.state == "declined":
        return "declined"
    if known.state == "none_stated":
        return "none"
    if known.state != "provided":
        return "unknown"
    value = normalise_pregnancy_intake(known.value)
    if value.state == "provided":
        return "signal"
    if value.state == "declined":
        return "declined"
    return "none" if value.state == "none_stated" else "unknown"


def is_none_phrase(text: str) -> bool:
    """True when the whole text is the person saying there is nothing ('none', 'no known allergies', 'n/a')."""
    core = " ".join(t for t in tokenize(text) if t not in _NONE_FILLER)
    return core in _NONE_PHRASES


# --------------------------------------------------------------------------- reading the database


def _clean(values: Iterable[object]) -> list[str]:
    out: list[str] = []
    for value in values:
        if isinstance(value, str) and value.strip():
            out.append(value.strip())
    return out


def _texts(known: Known[tuple[str, ...]]) -> Known[tuple[str, ...]]:
    """Provided list with none-phrases dropped: all none-phrases -> none_stated, nothing at all -> unknown."""
    items = _clean(known.value or ())
    real = [i for i in items if not is_none_phrase(i)]
    if real:
        return Known.provided(tuple(real))
    return Known.none_stated() if items else Known.unknown()


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))


def _all(conn: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return [tuple(row) for row in conn.execute(sql, params).fetchall()]


def _minutes(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    match = _TIME.search(value)
    if match is None:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    return hours * 60 + minutes if hours < 24 and minutes < 60 else None


def _hhmm(total: int) -> str:
    total %= 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _sleep_pattern(conn: sqlite3.Connection, today: date) -> Known[SleepPattern]:
    since = (today - timedelta(days=SLEEP_DAYS)).isoformat()
    rows = _all(
        conn,
        "SELECT bed_local, wake_local FROM sleep_log WHERE deleted_utc IS NULL AND night_of >= ? ORDER BY night_of",
        (since,),
    )
    if len(rows) < SLEEP_MIN_NIGHTS:
        return Known.unknown()
    wakes = [m for m in (_minutes(r[1]) for r in rows) if m is not None]
    beds = [m for m in (_minutes(r[0]) for r in rows) if m is not None]
    beds = [b + 1440 if b < 12 * 60 else b for b in beds]  # a 00:30 bedtime is late evening, not early morning
    return Known.provided(
        SleepPattern(
            nights=len(rows),
            median_wake=_hhmm(int(median_low(wakes))) if wakes else None,
            median_bed=_hhmm(int(median_low(beds))) if beds else None,
        )
    )


def _day_of(start_local: object, created_utc: object) -> date | None:
    if isinstance(start_local, str) and len(start_local) >= 10:
        try:
            return date.fromisoformat(start_local[:10])
        except ValueError:
            pass
    if isinstance(created_utc, int):
        return datetime.fromtimestamp(created_utc, tz=UTC).date()
    return None


def _activity_baseline(conn: sqlite3.Connection, today: date) -> Known[int]:
    rows = _all(
        conn,
        "SELECT start_local, created_utc, duration_min FROM activity_log"
        " WHERE deleted_utc IS NULL AND duration_min IS NOT NULL",
    )
    weeks = [0] * ACTIVITY_WEEKS
    seen = False
    for start_local, created_utc, minutes in rows:
        day = _day_of(start_local, created_utc)
        if day is None or not isinstance(minutes, int):
            continue
        age = (today - day).days
        if 0 <= age < 7 * ACTIVITY_WEEKS:
            weeks[age // 7] += minutes
            seen = True
    return Known.provided(int(median_low(weeks))) if seen else Known.unknown()


_CHANNELS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("activity_log", ("activity_as_stated", "notes", "original_text")),
    ("mood_log", ("mood_as_stated", "notes", "original_text")),
    ("sleep_log", ("awakenings_text", "notes", "original_text")),
    ("diet_log", ("meal_text", "original_text")),
    ("diet_notes", ("body",)),
    ("measurements", ("context_as_stated", "original_text")),
)


def _channel_symptoms(conn: sqlite3.Connection, since: int) -> int:
    """Recent rows from every log channel (not symptom_log) whose words mention pain, chest, dizzy or faint, plus a
    blood pressure reading at crisis level. Read-time defence in depth next to the structured safety events."""
    count = 0
    for table, columns in _CHANNELS:
        try:
            rows = conn.execute(
                f"SELECT {', '.join(columns)} FROM {table} WHERE deleted_utc IS NULL AND created_utc >= ?",  # noqa: S608
                (since,),
            ).fetchall()
        except sqlite3.Error:
            continue
        for row in rows:
            if symptom_text_hit(" ".join(str(c) for c in row if c)):
                count += 1
    try:
        for sys_, dia in conn.execute(
            "SELECT systolic, diastolic FROM measurements WHERE deleted_utc IS NULL AND created_utc >= ?"
            " AND kind='bp'",
            (since,),
        ).fetchall():
            if (isinstance(sys_, int) and sys_ >= BP_CRISIS[0]) or (isinstance(dia, int) and dia >= BP_CRISIS[1]):
                count += 1
    except sqlite3.Error:
        pass
    return count


def _flags(conn: sqlite3.Connection, now_utc: int, paused: object, caution_until: object) -> Flags:
    cleared = sticky.ed_cleared_utc(conn)
    minor_since = now_utc - MINOR_EVENT_DAYS * 86400
    ed_event = bool(
        _all(conn, "SELECT 1 FROM safety_events WHERE detector='ed_risk' AND created_utc > ? LIMIT 1", (cleared,))
    )  # no time window: an ED event holds until the Settings action clears it
    minor_event = bool(
        _all(conn, "SELECT 1 FROM safety_events WHERE detector='minor' AND created_utc >= ? LIMIT 1", (minor_since,))
    )
    since = now_utc - SYMPTOM_DAYS * 86400
    symptoms = _all(
        conn,
        "SELECT symptom_as_stated, body_site_as_stated, notes FROM symptom_log"
        " WHERE deleted_utc IS NULL AND created_utc >= ?",
        (since,),
    )
    pain = sum(1 for row in symptoms if _PAIN_WORDS & set(tokenize(" ".join(str(c) for c in row if c))))
    structured = len(
        _all(conn, "SELECT 1 FROM safety_events WHERE detector='red_flag' AND created_utc >= ?", (since,))
    )
    return Flags(
        ed_caution_active=(isinstance(caution_until, int) and caution_until > now_utc)
        or sticky.ed_active(conn, now_utc),
        ed_risk_event_recent=ed_event,
        minor_signal=paused == MINOR_PAUSE_REASON or minor_event,
        llm_paused_reason=paused if isinstance(paused, str) else None,
        recent_pain_entries=pain,
        recent_symptom_entries=len(symptoms) + structured + _channel_symptoms(conn, since),
    )


def _section(conn: sqlite3.Connection, name: str) -> str | None:
    rows = _all(conn, "SELECT body FROM context_sections WHERE section=?", (name,))
    body = rows[0][0] if rows else None
    return body.strip() if isinstance(body, str) and body.strip() else None


def build_context(conn: sqlite3.Connection, clock: Clock) -> PlanContext:
    """Assemble the context from stored rows. Read-only; every missing fact stays `unknown`."""
    now = clock.now_utc()
    now_utc = int(now.timestamp())
    today = now.date()

    adult: Known[bool] = Known.unknown()
    band: Known[str] = Known.unknown()
    region: Known[str] = Known.unknown()
    pregnancy: Known[str] = Known.unknown()
    sex: Known[str] = Known.unknown()
    paused: object = None
    caution: object = None
    age_col = "age_band" if _has_column(conn, "profile", "age_band") else "NULL"
    sex_col = "sex" if _has_column(conn, "profile", "sex") else "NULL"
    profile = _all(
        conn,
        "SELECT adult_confirmed, region, pregnancy_status, ed_caution_until_utc, llm_paused_reason, "  # noqa: S608
        f"{age_col}, {sex_col} FROM profile WHERE id=1",
    )
    if profile:
        adult_raw, region_raw, preg_raw, caution, paused, band_raw, sex_raw = profile[0]
        adult = Known.provided(bool(adult_raw))
        region = Known.provided(str(region_raw))
        pregnancy = normalise_pregnancy_intake(preg_raw)
        if sex_raw in ("prefer_not_to_say", "prefer_not"):  # the column stores prefer_not_to_say
            sex = Known.declined()
        elif isinstance(sex_raw, str) and sex_raw.strip():
            sex = Known.provided(sex_raw.strip().lower())
        if band_raw == "prefer_not":
            band = Known.declined()
        elif isinstance(band_raw, str):
            band = Known.provided(band_raw)

    entries = [
        ConditionEntry(str(name), "unsure" if status == "unsure" else "active")
        for name, status in _all(
            conn,
            "SELECT name_as_stated, status FROM conditions"
            " WHERE deleted_utc IS NULL AND status IN('active','unsure') ORDER BY id",
        )
        if isinstance(name, str) and name.strip()
    ]
    cleared_at = sticky.ed_cleared_utc(conn)
    history = tuple(
        str(name)
        for name, status, deleted, created in _all(
            conn, "SELECT name_as_stated, status, deleted_utc, created_utc FROM conditions ORDER BY id"
        )
        if isinstance(name, str)
        and name.strip()
        and (status == "past" or deleted is not None)
        and isinstance(created, int)
        and created > cleared_at
    )
    section_conditions = _section(conn, "conditions_as_stated")
    if section_conditions:
        entries.append(ConditionEntry(section_conditions))
    real_conditions = tuple(e for e in entries if not is_none_phrase(e.text))
    conditions: Known[tuple[ConditionEntry, ...]] = (
        Known.provided(real_conditions) if real_conditions else (Known.none_stated() if entries else Known.unknown())
    )

    meds = [
        MedicationEntry(str(name).strip(), str(kind))
        for name, kind in _all(
            conn,
            "SELECT name_as_stated, kind FROM medications WHERE deleted_utc IS NULL AND status='active' ORDER BY id",
        )
        if isinstance(name, str) and name.strip()
    ]
    real_meds = tuple(m for m in meds if not is_none_phrase(m.text))
    medications: Known[tuple[MedicationEntry, ...]] = (
        Known.provided(real_meds) if real_meds else (Known.none_stated() if meds else Known.unknown())
    )

    notes: dict[str, list[str]] = {"allergy_as_stated": [], "restriction_as_stated": [], "preference": [], "note": []}
    for kind, body in _all(conn, "SELECT kind, body FROM diet_notes WHERE deleted_utc IS NULL ORDER BY id"):
        if isinstance(kind, str) and kind in notes:
            notes[kind].append(str(body))

    goals = _clean(
        r[0]
        for r in _all(conn, "SELECT statement FROM goals WHERE deleted_utc IS NULL AND status='active' ORDER BY id")
    )
    goals_section = _section(conn, "goals")
    if goals_section:
        goals.append(goals_section)
    allergies = [*notes["allergy_as_stated"], *_clean([_section(conn, "allergies_as_stated")])]
    preferences = [*notes["preference"], *_clean([_section(conn, "preferences")])]
    schedule = _section(conn, "routines")
    other = _clean([*notes["note"], _section(conn, "other"), _section(conn, "care_team")])

    return PlanContext(
        adult_confirmed=adult,
        age_band=band,
        region=region,
        pregnancy_status=pregnancy,
        sex=sex,
        goals=_texts(Known.provided(tuple(goals))) if goals else Known.unknown(),
        conditions=conditions,
        medications=medications,
        allergies=_texts(Known.provided(tuple(allergies))) if allergies else Known.unknown(),
        restrictions=_texts(Known.provided(tuple(notes["restriction_as_stated"])))
        if notes["restriction_as_stated"]
        else Known.unknown(),
        preferences=_texts(Known.provided(tuple(preferences))) if preferences else Known.unknown(),
        activity_baseline_min_per_week=_activity_baseline(conn, today),
        schedule=Known.provided(schedule) if schedule else Known.unknown(),
        sleep_pattern=_sleep_pattern(conn, today),
        other_text=tuple(other),
        ed_history_texts=history,
        flags=_flags(conn, now_utc, paused, caution),
    )
