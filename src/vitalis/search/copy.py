"""Fixed strings for the search flow. None is generated. Safety copy lives in `safety/copy.py`."""

from __future__ import annotations

__all__ = [
    "ALL_FIXED",
    "NOT_SENT",
    "NO_RELIABLE_SOURCE",
    "PRIVACY_BLOCKED",
    "SEARCH_PREFIX",
    "WHAT_TRIED_HEADING",
    "plural",
]

SEARCH_PREFIX = "Searching the web for: "
NO_RELIABLE_SOURCE = "No reliable source found."
WHAT_TRIED_HEADING = "What was tried:"
PRIVACY_BLOCKED = "I can't turn this into a web search without sending personal details. Try a short, general question."
NOT_SENT = "[nothing was sent]"

TRIED_SEARCHED = "Searched for: {query}"
TRIED_UNAVAILABLE = "Web search was not available, so nothing was checked."
TRIED_PROVIDERS = "Sources asked: {providers}"
TRIED_NO_PASSAGE = "No passage was found that a trusted health source supports."
TRIED_UNVERIFIED = "{count} not verified against the page they came from."
TRIED_LOW_TIER = "{count} came from lower-quality sites (blogs, forums, news or general sites) and cannot stand alone."
TRIED_BLOCKED = "{count} came from shopping or misinformation sites and were dropped."
TRIED_INSTRUCTION = "{count} dropped as instruction-like text."
TRIED_MALFORMED = "{count} dropped because the source details were incomplete."
TRIED_UNREADABLE = "{count} could not be read."
TRIED_MODEL_REJECTED = "The remaining passages did not produce a statement that could be checked against them."
TRUSTED_NOTE = "Only health services, regulators, national agencies, guideline bodies, PubMed, MedlinePlus and a short list of medical organisations count as sources."  # noqa: E501

ALL_FIXED: tuple[str, ...] = (
    SEARCH_PREFIX,
    NO_RELIABLE_SOURCE,
    WHAT_TRIED_HEADING,
    PRIVACY_BLOCKED,
    NOT_SENT,
    TRIED_SEARCHED,
    TRIED_UNAVAILABLE,
    TRIED_PROVIDERS,
    TRIED_NO_PASSAGE,
    TRIED_UNVERIFIED,
    TRIED_LOW_TIER,
    TRIED_BLOCKED,
    TRIED_INSTRUCTION,
    TRIED_MALFORMED,
    TRIED_UNREADABLE,
    TRIED_MODEL_REJECTED,
    TRUSTED_NOTE,
)


def plural(count: int, noun: str) -> str:
    """`1 claim`, `3 claims`."""
    return f"{count} {noun}{'' if count == 1 else 's'}"
