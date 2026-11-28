"""Fixed strings owned by the LLM layer. None of them is generated. Safety copy lives in `safety/copy.py`."""

from __future__ import annotations

__all__ = [
    "ALL_FIXED",
    "BUTTON_ADD_MANUALLY",
    "DOSING_NOTICE",
    "NON_ENGLISH",
    "NOT_STRUCTURED",
    "NO_SOURCES",
    "NO_SOURCES_OPTIONS",
    "WEEKLY_TEMPLATE_HEADING",
]

NOT_STRUCTURED = "Saved as a note. Couldn't structure it."
BUTTON_ADD_MANUALLY = "Add manually"
NON_ENGLISH = "This assistant works in English; please rephrase."
NO_SOURCES = "I couldn't find verified information from trusted health sources for this, so I won't guess."
NO_SOURCES_OPTIONS = (
    "Add to my clinician questions",
    "Search MedlinePlus yourself",
    "Try different words",
)
DOSING_NOTICE = (
    "This source includes dosing details meant for general populations; open it and discuss with your pharmacist."
)
WEEKLY_TEMPLATE_HEADING = "Facts from your log this week:"

ALL_FIXED: tuple[str, ...] = (
    NOT_STRUCTURED,
    BUTTON_ADD_MANUALLY,
    NON_ENGLISH,
    NO_SOURCES,
    *NO_SOURCES_OPTIONS,
    DOSING_NOTICE,
    WEEKLY_TEMPLATE_HEADING,
)
