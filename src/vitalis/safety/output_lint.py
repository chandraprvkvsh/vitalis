"""Output lint for every free-text field the model returns.

Field-scoped regex families (PLAN 5.7). On a hit the whole field is replaced with the fixed template and a
`SafetyEvent` value is returned. The only exemption is exact equality with a verbatim span of the user's own
input; a model's claim that text was quoted never exempts it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from vitalis.safety import _data
from vitalis.safety.copy import LINT_REPLACEMENT
from vitalis.safety.events import SafetyEvent, make_event
from vitalis.safety.normalize import normalize

FieldKind = Literal["note", "lab_vital", "summary", "ask"]
_DATA = _data.load("lint")
_SCOPES: dict[str, frozenset[str]] = {kind: frozenset(families) for kind, families in _DATA["scopes"].items()}
# `{condition}` in a rule expands to the controlled health-condition list (wave 10b, D3), as whole words
_LISTS = _data.word_lists(_DATA)
CONDITION = r"\b(?:" + "|".join(_LISTS.get("condition", ())) + r")\b"


def _expand(pattern: str) -> str:
    return pattern.replace("{condition}", CONDITION)


_RULES = tuple(
    (str(e["id"]), str(e["family"]), tuple(re.compile(_expand(r)) for r in e["regex"])) for e in _DATA["rules"]
)
RULESET_VERSION = int(_DATA["version"])


@dataclass(frozen=True)
class LintHit:
    rule_id: str
    family: str


@dataclass(frozen=True)
class LintResult:
    text: str
    """The text to show: the original when clean or exempt, the fixed template after a hit."""
    ok: bool
    exempt: bool
    hits: tuple[LintHit, ...]
    events: tuple[SafetyEvent, ...]


def is_verbatim_span(text: str, user_input: str | None) -> bool:
    """True only when `text` is non-empty and exactly equals a contiguous span of `user_input`."""
    return bool(text) and user_input is not None and text in user_input


def scan_text(text: str, kind: FieldKind) -> tuple[LintHit, ...]:
    """Lint hits for `text` in a field of this kind (no exemption logic)."""
    families = _SCOPES[kind]
    norm = normalize(text)
    return tuple(
        LintHit(rule_id, family)
        for rule_id, family, regexes in _RULES
        if family in families and any(r.search(norm) for r in regexes)
    )


def lint_field(text: str, kind: FieldKind, *, user_input: str | None = None) -> LintResult:
    """Lint one model-written field. `user_input` is the raw capture the field's text may quote verbatim."""
    if is_verbatim_span(text, user_input):
        return LintResult(text, True, True, (), ())
    hits = scan_text(text, kind)
    if not hits:
        return LintResult(text, True, False, (), ())
    events = tuple(
        make_event("output_lint", h.rule_id, RULESET_VERSION, "post", h.family, "replaced_with_template", text)
        for h in hits
    )
    return LintResult(LINT_REPLACEMENT, False, False, hits, events)
