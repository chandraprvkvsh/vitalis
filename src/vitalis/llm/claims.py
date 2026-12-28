"""The claims adapter interface for `answer_with_sources`.

Vitalis codes against this module only, never against verified-search's types (PLAN 3.4). The search adapter
(H4) converts verified-search `VerifiedClaim` objects into `Claim`. A claim is usable only when it is verified and
sits in tier 1 or 2; unverified or tier-3 text never reaches the model.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

__all__ = ["Claim", "ClaimsProvider", "usable"]

USABLE_TIERS = (1, 2)


@dataclass(frozen=True, slots=True)
class Claim:
    id: str
    """Short id the model cites, such as "C1"."""
    quote: str
    """The verified passage from the source, verbatim."""
    source_url: str
    source_title: str
    tier: int
    """1 = official health service, 2 = reputable medical organisation; larger is worse."""
    verified: bool
    checked_on: str
    """ISO date the quote was last checked against the page."""


class ClaimsProvider(Protocol):
    """Anything that can turn a (minimised) question into verified-search style claims."""

    def claims_for(self, question: str) -> Sequence[Claim]: ...


def usable(claim: Claim, *, tier1_only: bool = False) -> bool:
    tiers = (1,) if tier1_only else USABLE_TIERS
    return claim.verified and claim.tier in tiers and bool(claim.quote.strip())
