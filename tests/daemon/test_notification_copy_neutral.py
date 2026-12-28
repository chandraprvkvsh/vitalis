"""Notification text is plain and neutral: no advice, no medical claims, nothing about medicines or treatment."""

from __future__ import annotations

import re

import pytest

from vitalis.daemon import copy, nudges
from vitalis.web.routes import notifications as notif_routes

ADVICE_WORDS = (
    "should", "must", "need to", "needs to", "ought", "have to", "recommend", "advise", "advice", "suggest",
    "doctor", "physician", "clinician", "nurse", "pharmacist", "therapist", "medic", "medicine", "medication",
    "prescri", "dose", "dosage", "tablet", "pill", "drug", "supplement", "treat", "therapy", "cure", "diagnos",
    "symptom", "disease", "illness", "condition", "healthy", "unhealthy", "healthier", "diet", "calorie", "weight",
    "risk", "safe", "danger", "harm", "avoid", "prevent", "improve", "benefit", "good for", "bad for", "better",
    "lose", "gain", "burn", "eat less", "eat more", "sleep more", "sleep less", "exercise more", "cut down",
    "don't", "do not", "stop", "urgent", "important", "warning",
)  # fmt: skip
_PATTERN = re.compile("|".join(re.escape(w) for w in ADVICE_WORDS), re.IGNORECASE)
NUDGE_TEMPLATES = {k: v for k, v in copy.TEMPLATES.items() if k.startswith("nudge_") or k == "test"}


def test_every_nudge_kind_has_a_template() -> None:
    assert {f"nudge_{k}" for k in copy.NUDGE_KINDS} <= set(copy.TEMPLATES)
    assert set(nudges.KINDS) == set(copy.NUDGE_KINDS)


@pytest.mark.parametrize("name", sorted(NUDGE_TEMPLATES))
def test_nudge_text_holds_no_advice_words(name: str) -> None:
    assert _PATTERN.search(NUDGE_TEMPLATES[name]) is None, (name, NUDGE_TEMPLATES[name])


def test_all_notification_templates_pass_the_deny_list_except_user_label_slots() -> None:
    for name, text in copy.TEMPLATES.items():
        if name == "quiet_mark":
            continue  # "You set this one": the person's own reminder, not a nudge
        assert _PATTERN.search(text.replace("{label}", "").replace("{zone}", "")) is None, name


def test_the_deny_list_actually_catches_advice() -> None:
    for bad in ("You should sleep more", "Remember your medication", "Take your dose", "Avoid sugar", "See a doctor"):
        assert _PATTERN.search(bad), bad


def test_nudge_text_is_short_and_has_no_numbers_or_health_values() -> None:
    for text in NUDGE_TEMPLATES.values():
        assert len(text) <= 80 and not re.search(r"\d", text)


def test_no_nudge_kind_is_about_medicines_or_treatment() -> None:
    labels = " ".join(label for _k, label, _t in notif_routes.KIND_LABELS).lower()
    for word in ("medic", "dose", "pill", "tablet", "treat", "prescri"):
        assert word not in labels
    assert not any("med" in kind for kind in nudges.KINDS)
