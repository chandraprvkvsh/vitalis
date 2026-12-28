"""Deterministic notification copy and the copy lint.

Every title and body is built from the fixed templates below. The only words of the person's own that can appear are
their reminder label, and only when they opted in (`reminder_show_label`). No model text is ever shown.

Rules enforced at import time (a violation stops the daemon from starting, so it cannot ship by accident):
- no shame words, streaks, scores or rankings;
- the app never says "take" (or any dose word): a reminder says only "Reminder: <the person's own label>";
- by default the body is generic, so nothing about health appears on a lock screen.
The label is the person's own text and is not linted or rewritten, apart from control characters and length.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

__all__ = [
    "BANNED",
    "EXTRA_BANNED",
    "NO_DOSE_WORDS",
    "NUDGE_KINDS",
    "TEMPLATES",
    "TITLE",
    "CopyLintError",
    "assert_clean",
    "digest",
    "lint",
    "lint_templates",
    "missed",
    "nudge",
    "probe_message",
    "reminder",
    "safe_label",
    "zone_prompt",
]

TITLE = "Vitalis"
MAX_LABEL = 80
MAX_DIGEST_LINES = 10

BANNED = (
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
)
EXTRA_BANNED = ("streak", "streaks", "score", "scores", "points", "leaderboard", "ranking")
NO_DOSE_WORDS = ("take", "takes", "taking", "took", "taken", "dose", "doses", "dosage", "pill", "pills")


def _compile(words: Sequence[str]) -> dict[str, re.Pattern[str]]:
    return {w: re.compile(re.escape(w) if w == "!!" else rf"\b{re.escape(w)}\b", re.IGNORECASE) for w in words}


_PATTERNS = {**_compile(BANNED), **_compile(EXTRA_BANNED), **_compile(NO_DOSE_WORDS)}


class CopyLintError(ValueError):
    """A banned word was found in notification copy."""


def lint(text: str) -> list[str]:
    """Banned words found in `text` (empty list means clean)."""
    return [word for word, pattern in _PATTERNS.items() if pattern.search(text)]


def assert_clean(text: str) -> str:
    found = lint(text)
    if found:
        raise CopyLintError(f"banned word(s) in notification copy: {found}")
    return text


TEMPLATES: dict[str, str] = {
    "title": TITLE,
    "reminder_generic": "You have a reminder",
    "reminder_label": "Reminder: {label}",
    "quiet_mark": "You set this one, so it arrived during quiet hours.",
    "digest_generic_one": "You have 1 reminder",
    "digest_generic_many": "You have {count} reminders",
    "digest_more": "...and {n} more",
    "missed_generic": "A reminder was not shown at the time",
    "missed_label": "Reminder: {label} (not shown at the time)",
    "nudge_log_today": "Want to log today? Only if it suits you.",
    "nudge_weekly_summary": "Your weekly summary is ready.",
    "nudge_daily_actions": "Today's actions are ready to look at.",
    "nudge_log_sleep": "Want to log last night's sleep? Only if it suits you.",
    "nudge_log_activity": "Want to log any movement today? Only if it suits you.",
    "nudge_log_meals": "Want to note what you ate today? Only if it suits you.",
    "nudge_habit_checkin": "Time for a habit check-in, if you want one.",
    "nudge_weekly_review": "Your weekly review is there whenever you want it.",
    "test": "This is a test notification. Nothing needs doing.",
    "zone_body": "You seem to be in {zone} now. Switch?",
}
NUDGE_KINDS = (
    "log_today",
    "weekly_summary",
    "daily_actions",
    "log_sleep",
    "log_activity",
    "log_meals",
    "habit_checkin",
    "weekly_review",
)


def lint_templates(templates: Mapping[str, str]) -> None:
    """Raise CopyLintError for the first template that holds a banned word. Run on TEMPLATES at import."""
    for name, skeleton in templates.items():
        found = lint(skeleton)
        if found:
            raise CopyLintError(f"template {name!r} holds banned word(s): {found}")


lint_templates(TEMPLATES)


def safe_label(text: str, limit: int = MAX_LABEL) -> str:
    """The person's own label, cleaned for display: control characters and newlines become spaces or vanish."""
    cleaned = "".join(" " if ch in "\r\n\t" else ("" if ord(ch) < 32 or ord(ch) == 127 else ch) for ch in text)
    one_line = " ".join(cleaned.split())
    if len(one_line) <= limit:
        return one_line
    return one_line[: limit - 1].rstrip() + "…"


def _with_quiet(body: str, in_quiet: bool) -> str:
    return f"{body}\n{TEMPLATES['quiet_mark']}" if in_quiet else body


def reminder(label: str, *, show_label: bool = False, in_quiet: bool = False) -> tuple[str, str]:
    """Title and body for one reminder. Generic unless the person opted in to seeing their label."""
    clean = safe_label(label)
    body = TEMPLATES["reminder_label"].format(label=clean) if show_label and clean else TEMPLATES["reminder_generic"]
    return TITLE, _with_quiet(body, in_quiet)


def digest(labels: Sequence[str], *, show_label: bool = False, in_quiet: bool = False) -> tuple[str, str]:
    """One notification for several reminders due together."""
    if show_label:
        lines = [TEMPLATES["reminder_label"].format(label=safe_label(x)) for x in labels[:MAX_DIGEST_LINES]]
        if len(labels) > MAX_DIGEST_LINES:
            lines.append(TEMPLATES["digest_more"].format(n=len(labels) - MAX_DIGEST_LINES))
        body = "\n".join(lines)
    elif len(labels) == 1:
        body = TEMPLATES["digest_generic_one"]
    else:
        body = TEMPLATES["digest_generic_many"].format(count=len(labels))
    return TITLE, _with_quiet(body, in_quiet)


def missed(label: str, *, show_label: bool = False) -> tuple[str, str]:
    clean = safe_label(label)
    if show_label and clean:
        return TITLE, TEMPLATES["missed_label"].format(label=clean)
    return TITLE, TEMPLATES["missed_generic"]


def nudge(kind: str) -> tuple[str, str]:
    """Soft prompt text. Raises KeyError for an unknown kind. Contains no health detail."""
    return TITLE, TEMPLATES[f"nudge_{kind}"]


def probe_message() -> tuple[str, str]:
    """Text of the 'Send a test notification' button."""
    return TITLE, TEMPLATES["test"]


def zone_prompt(zone: str) -> tuple[str, str]:
    return TITLE, TEMPLATES["zone_body"].format(zone=safe_label(zone, 64))
