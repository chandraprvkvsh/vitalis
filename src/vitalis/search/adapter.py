"""The adapter between verified-search and `llm.claims.Claim` (PLAN 3.4).

Vitalis codes against `Researcher` (defined here), never against verified-search's types. Two steps:

1. `report_from_result` reads a verified-search `ResearchResult` by attribute access (no import of its types) into
   our own `ResearchReport`. A claim counts as verified only with verdict `verified` and a known source; snippet-only,
   needs-entailment, unsupported and rejected claims are not.
2. `adapt` turns a report into `Claim` objects, fail-closed: unverified claims, malformed claims, instruction-like
   text, blocked sites and claims from sources below tier 2 are dropped and counted. Our own allowlist decides the
   tier (never better than what verified-search says), so a blog or forum can never be the sole source.

`VerifiedSearchResearcher` imports verified-search lazily inside `research`; without the package it raises
`ResearchUnavailable` and the caller fails closed.
"""

from __future__ import annotations

import importlib.util
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol, TypeVar

from vitalis.llm import claims as claims_mod
from vitalis.llm import injection
from vitalis.search.allowlist import classify_url

__all__ = [
    "MAX_CLAIMS",
    "AdaptResult",
    "RawClaim",
    "ResearchReport",
    "ResearchUnavailable",
    "Researcher",
    "VerifiedSearchResearcher",
    "adapt",
    "report_from_result",
    "verified_search_available",
]

MAX_CLAIMS = 8
MAX_QUOTE_CHARS = 1500
MAX_TITLE_CHARS = 300
STATUSES = ("answered", "partial", "no_reliable_sources", "research_unavailable", "blocked_private")
Status = Literal["answered", "partial", "no_reliable_sources", "research_unavailable", "blocked_private"]
_NAME = re.compile(r"[a-z0-9_-]{1,24}")
_T = TypeVar("_T")


class ResearchUnavailable(Exception):
    """Search cannot run (package missing, misconfigured, or it failed). The message is safe to log, never shown."""


@dataclass(frozen=True)
class RawClaim:
    """One claim as the search package reports it, before our checks."""

    claim_text: str
    quote: str
    """The passage taken from the source itself (never the model's wording)."""
    url: str
    title: str
    tier: int | None
    verified: bool
    source_id: str


@dataclass(frozen=True)
class ResearchReport:
    status: Status
    claims: tuple[RawClaim, ...]
    providers_tried: tuple[str, ...] = ()
    pages_unreadable: int = 0


class Researcher(Protocol):
    """Anything that can research a (minimised) query. `health=True` asks for the strict health routing."""

    def research(self, query: str, *, health: bool = True) -> ResearchReport: ...


@dataclass(frozen=True)
class AdaptResult:
    claims: tuple[claims_mod.Claim, ...]
    dropped: Mapping[str, int]
    """Counts by reason: unverified, malformed, instruction_like, blocked_domain, low_tier, duplicate, over_cap."""


# ------------------------------------------------------------------------------------------------ adapt


def adapt(report: ResearchReport, *, today: str) -> AdaptResult:
    """Map a report to usable claims. Unverified or low-tier claims never come out."""
    try:
        date.fromisoformat(today)
    except ValueError as exc:
        raise ValueError("today must be an ISO date such as 2026-11-28") from exc
    dropped: Counter[str] = Counter()
    kept: list[tuple[int, RawClaim]] = []
    seen: set[tuple[str, str]] = set()
    for raw in report.claims:
        if not raw.verified:
            dropped["unverified"] += 1
            continue
        quote, title = raw.quote.strip(), raw.title.strip()
        verdict = classify_url(raw.url)
        if (
            not quote or len(quote) > MAX_QUOTE_CHARS or not title or len(title) > MAX_TITLE_CHARS
            or (verdict.blocked and verdict.kind == "invalid")
        ):  # fmt: skip
            dropped["malformed"] += 1
            continue
        if any(injection.scan_markers(text) for text in (quote, raw.claim_text, title)):
            dropped["instruction_like"] += 1
            continue
        if verdict.blocked:
            dropped["blocked_domain"] += 1
            continue
        tier = max(verdict.tier, raw.tier if raw.tier in (1, 2, 3) else 3)
        if tier > 2:
            dropped["low_tier"] += 1
            continue
        key = (raw.url.split("#", 1)[0], " ".join(quote.split()).lower())
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        kept.append((tier, RawClaim(raw.claim_text, quote, raw.url.strip(), title, tier, True, raw.source_id)))
    kept.sort(key=lambda pair: pair[0])  # stable: better tiers first, then the search package's order
    if len(kept) > MAX_CLAIMS:
        dropped["over_cap"] += len(kept) - MAX_CLAIMS
        kept = kept[:MAX_CLAIMS]
    claims = tuple(
        claims_mod.Claim(f"C{i}", raw.quote, raw.url, raw.title, tier, True, today)
        for i, (tier, raw) in enumerate(kept, start=1)
    )
    return AdaptResult(claims, dict(dropped))


# ------------------------------------------------------------------------------- verified-search shapes


def _value(item: Any) -> str:
    return str(getattr(item, "value", item))


def _tier(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def report_from_result(result: Any) -> ResearchReport:
    """Read a verified-search `ResearchResult` (by attribute access) into our own report. Text from notes is dropped."""
    status = _value(getattr(result, "status", "research_unavailable"))
    if status not in STATUSES:
        status = "research_unavailable"
    sources = {str(getattr(s, "id", "")): s for s in getattr(result, "sources", ()) or ()}
    claims: list[RawClaim] = []
    for vc in getattr(result, "verified_claims", ()) or ():
        source = sources.get(str(getattr(vc, "source_id", "")))
        verdict = _value(getattr(vc, "verdict", ""))
        claims.append(
            RawClaim(
                str(getattr(vc, "claim_text", "")),
                str(getattr(vc, "source_span", "")),
                str(getattr(source, "url", "")) if source is not None else "",
                str(getattr(source, "title", "")) if source is not None else "",
                _tier(getattr(source, "tier", None)),
                verdict == "verified" and source is not None,
                str(getattr(vc, "source_id", "")),
            )
        )
    diagnostics = getattr(result, "diagnostics", None)
    providers: list[str] = []
    for event in getattr(diagnostics, "provider_events", ()) or ():
        name = str(getattr(event, "provider", "")).lower()
        if _NAME.fullmatch(name) and name not in providers:
            providers.append(name)
    unreadable = sum(
        1 for page in getattr(diagnostics, "pages", ()) or () if _value(getattr(page, "read_status", "")) in
        ("not_readable", "error")
    )  # fmt: skip
    return ResearchReport(status, tuple(claims), tuple(providers), unreadable)  # type: ignore[arg-type]


# --------------------------------------------------------------------------------------- the real thing


def verified_search_available() -> bool:
    """True when the optional `verified-search` package can be imported (checked without importing it)."""
    try:
        return importlib.util.find_spec("verified_search") is not None
    except (ImportError, ValueError):
        return False


def _run_blocking(fn: Callable[[], _T]) -> _T:
    """Run a blocking call even from a thread that already has an event loop."""
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return fn()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn).result()


class VerifiedSearchResearcher:
    """`Researcher` backed by the real verified-search client. The package is imported on first use only."""

    def __init__(self, client: Any = None, *, deny_terms: Sequence[str] = ()) -> None:
        self._client = client
        self._deny = tuple(deny_terms)

    def research(self, query: str, *, health: bool = True) -> ResearchReport:
        try:
            from verified_search.client import SearchClient
        except ImportError as exc:
            raise ResearchUnavailable("verified-search is not installed") from exc
        try:
            client = self._client or SearchClient.from_env()
            self._client = client
            mode = "health" if health else "auto"
            result = _run_blocking(lambda: client.research_sync(query, mode=mode, deny_terms=self._deny))
        except Exception as exc:
            raise ResearchUnavailable(f"verified-search failed: {type(exc).__name__}") from exc
        return report_from_result(result)
