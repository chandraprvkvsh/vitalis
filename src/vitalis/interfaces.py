"""Shared contracts between phases (Vitalis PLAN section 3). Adapted from Momentum.

Only Protocols and immutable dataclasses live here. Implementations live elsewhere:
`SystemClock`/`FakeClock` in `clock.py`, `resolve_when` in `timeutil/whenspec.py` (H2),
the LLM client in `llm/client.py` (H3), notifiers in `daemon/notifiers.py` (H6),
the transcriber in `voice/stt.py` (H9).

Conventions: instants are timezone-aware UTC `datetime`s; local wall times are naive
`datetime`s paired with an IANA zone name; dates are `datetime.date`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

# --------------------------------------------------------------------------- clock


@runtime_checkable
class Clock(Protocol):
    """Source of the current time. Production uses SystemClock; tests use FakeClock."""

    def now_utc(self) -> datetime:
        """Return the current instant as a timezone-aware UTC datetime."""
        ...


# --------------------------------------------------------------------------- LLM

LLMOutcome = Literal["ok", "ok_after_retry", "invalid", "http_error", "timeout", "blocked_by_safety"]
"""Matches the CHECK constraint on `llm_calls.outcome`."""

ChatMessage = Mapping[str, str]
"""One chat message: {"role": "system"|"user"|"assistant", "content": "..."}."""


@dataclass(frozen=True, slots=True)
class Usage:
    """Token usage reported by the server. Both are None when the server omits usage."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class LLMResult:
    """Result of one structured call. `data` is None unless validation succeeded."""

    data: dict[str, Any] | None
    raw: str
    usage: Usage
    outcome: LLMOutcome


class LLM(Protocol):
    """Structured-output LLM access. Implementations validate, retry once, and never raise on bad output."""

    def complete_json(
        self,
        task: str,
        messages: Sequence[ChatMessage],
        schema: dict[str, Any],
        max_tokens: int,
        reasoning: str,
    ) -> LLMResult:
        """Run one task. `reasoning` is a reasoning_effort value such as "none"."""
        ...


# --------------------------------------------------------------------------- notifications

NotificationKind = Literal["reminder", "digest", "review_prompt", "system"]


@dataclass(frozen=True, slots=True)
class Notification:
    """What the daemon asks a Notifier to show."""

    kind: NotificationKind
    title: str
    body: str
    soft: bool
    """Soft nudges count against the daily budget and respect quiet hours; explicit reminders do not."""
    instance_id: int | None = None
    actions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    ok: bool
    server_id: int | None = None
    """Notification id returned by the desktop server, when there is one."""
    error: str | None = None


class Notifier(Protocol):
    def send(self, notification: Notification) -> DeliveryResult:
        """Deliver one notification. Must not raise for delivery failures; return ok=False."""
        ...


# --------------------------------------------------------------------------- voice


@dataclass(frozen=True, slots=True)
class Segment:
    start_s: float
    end_s: float
    text: str
    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    segments: tuple[Segment, ...]
    duration_s: float


class Transcriber(Protocol):
    def transcribe(self, path: Path) -> Transcript:
        """Transcribe an audio file. The caller owns deleting the file."""
        ...


# --------------------------------------------------------------------------- time resolution

WhenType = Literal["date", "weekday", "offset", "month", "relative_day", "monthday"]
PartOfDay = Literal["morning", "afternoon", "evening", "tonight", "night"]


@dataclass(frozen=True, slots=True)
class WhenSpec:
    """A time expression extracted by the LLM. The model never outputs computed timestamps.

    Which fields are used depends on `type` (Momentum PLAN section 4.2):
    - date: `date` (ISO YYYY-MM-DD), optional `time` (HH:MM) or `part_of_day`
    - weekday: `weekday` (0=Monday..6=Sunday), `which` ("this" or "next"), optional time/part_of_day
    - offset: `days`, `hours`, `minutes` from now
    - month: `month` (1-12), optional `year`, `edge` ("start", "end" or "unclear")
    - relative_day: `days` (0 = today, 1 = tomorrow, ...), optional time/part_of_day
    - monthday: `day` (1-31); code picks the month (next occurrence of that day of month)

    Every form may carry an optional IANA `tz`, which pins it to that zone (fixed_zone) instead of
    the caller's current zone. `{type:"date"}` is only valid when the note itself wrote a day and month.
    """

    type: WhenType
    date: str | None = None
    time: str | None = None
    part_of_day: PartOfDay | None = None
    weekday: int | None = None
    which: Literal["this", "next"] | None = None
    days: int = 0
    hours: int = 0
    minutes: int = 0
    month: int | None = None
    year: int | None = None
    edge: Literal["start", "end", "unclear"] | None = None
    day: int | None = None
    tz: str | None = None


@dataclass(frozen=True, slots=True)
class Prefs:
    """User preferences that affect time resolution."""

    part_of_day_times: Mapping[str, str] = field(
        default_factory=lambda: {
            "morning": "09:00",
            "afternoon": "14:00",
            "evening": "19:00",
            "tonight": "20:00",
            "night": "22:00",
        }
    )
    default_time: str = "09:00"
    """Wall time used when a date has no time and no part of day."""


@dataclass(frozen=True, slots=True)
class ResolvedTime:
    local: datetime
    """Naive local wall time (date-only values use 00:00 with `date_only` set)."""
    tz: str
    utc: datetime
    dst_adjusted: bool = False
    """True when the wall time did not exist (spring-forward gap) and was shifted forward."""
    date_only: bool = False
    clamped: bool = False
    """True when a day of month (for example the 30th) did not exist and was moved to the last day."""


@dataclass(frozen=True, slots=True)
class Ambiguity:
    """Returned instead of a time when the expression has more than one sensible reading."""

    reason: str
    candidates: tuple[date, ...]
    """Candidate dates, for example the start and the end of a month."""


class WhenResolver(Protocol):
    """Signature of `resolve_when` (implemented in `timeutil/whenspec.py`, P1). Pure function."""

    def __call__(self, spec: WhenSpec, now_utc: datetime, tz: str, prefs: Prefs) -> ResolvedTime | Ambiguity: ...
