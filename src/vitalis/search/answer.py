"""`ask_with_search`: one question, answered only from verified, allowlisted sources, or not at all.

Order, fixed: safety gate on the raw question (red flags, crisis, medicine change and dosing, eating disorder, minors,
pregnancy and a paused profile go to fixed copy and NO search) -> minimise -> user confirms the exact query -> search
-> adapt (verified, allowlisted, no instructions) -> `answer_with_sources` -> final lint -> coverage statement ->
`search_log` row and audit row. Every failure path ends in "No reliable source found" plus what was tried. There is
never a model-only answer: the model is not called unless at least one verified claim from a tier 1 or 2 source
survives the adapter.

Privacy: the question text stays in this function. The researcher, the model, `search_log`, `audit_log` and the
safety events only ever see the minimised query (or hashes). The local model also gets the minimised query, not
the raw question.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from vitalis.db import repo
from vitalis.db.connection import write_tx
from vitalis.llm import fixed
from vitalis.llm.tasks import TaskResult, Tasks
from vitalis.safety import copy as safety_copy
from vitalis.safety import lint_field
from vitalis.safety.copy import Card
from vitalis.safety.events import SafetyEvent
from vitalis.safety.gate import GateContext, GateResult
from vitalis.search import copy as search_copy
from vitalis.search.adapter import AdaptResult, Researcher, ResearchReport, ResearchUnavailable, adapt
from vitalis.search.minimise import MinimisedQuery, SearchProfile, leak_findings, load_profile, minimise

__all__ = ["QueryProposal", "SearchAnswer", "ask_with_search", "render_text"]

Status = Literal["answered", "no_reliable_source", "blocked", "cancelled", "needs_confirmation", "privacy_blocked"]
Choice = Literal["send", "send_with_terms", "cancel"]
_CHOICES = ("send", "send_with_terms", "cancel")


@dataclass(frozen=True)
class QueryProposal:
    """What the user is asked to approve. `shown` is the exact text to display; nothing else is ever sent."""

    query: str | None
    """The generic query (medication and diagnosis names withheld). None when only the with-terms variant exists."""
    query_with_terms: str | None
    sensitive_terms: tuple[str, ...]
    removed: Mapping[str, int]
    age_band: str | None = None

    @property
    def shown(self) -> str | None:
        return f"{search_copy.SEARCH_PREFIX}{self.query}" if self.query else None

    @property
    def shown_with_terms(self) -> str | None:
        return f"{search_copy.SEARCH_PREFIX}{self.query_with_terms}" if self.query_with_terms else None


@dataclass(frozen=True)
class SearchAnswer:
    status: Status
    message: str = ""
    query: str | None = None
    """The exact query that was sent (None when nothing was sent)."""
    shown_query: str | None = None
    cards: tuple[Card, ...] = ()
    points: tuple[Mapping[str, Any], ...] = ()
    sources: tuple[Mapping[str, Any], ...] = ()
    notice: str | None = None
    uncertainty: str | None = None
    needs_clinician_reason: str | None = None
    tried: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    dropped: Mapping[str, int] = field(default_factory=dict)
    footer: str = safety_copy.FOOTER
    coverage_statement: str = safety_copy.COVERAGE_STATEMENT
    search_log_id: int | None = None
    task: TaskResult | None = None


# ------------------------------------------------------------------------------------------- rendering


def render_text(answer: SearchAnswer) -> str:
    """Plain text of what the user sees, for a terminal or a test. Only fixed copy and verified text."""
    lines: list[str] = []
    if answer.status == "answered":
        lines.append(answer.shown_query or "")
        for card in answer.cards:
            lines.append(card.text)
        for point in answer.points:
            ids = ", ".join(point["claim_ids"])
            lines.append(f"- {point['text']} [{ids}]")
        if answer.notice:
            lines.append(answer.notice)
        if answer.needs_clinician_reason:
            lines.append(answer.needs_clinician_reason)
        lines.append("Sources:")
        for src in answer.sources:
            lines.append(
                f"[{src['id']}] {src['title']} - {src['url']} (tier {src['tier']}, checked {src['checked_on']})"
            )
        if answer.uncertainty:
            lines.append(answer.uncertainty)
    elif answer.status == "no_reliable_source":
        lines.append(search_copy.NO_RELIABLE_SOURCE)
        for card in answer.cards:
            lines.append(card.text)
        lines.append(search_copy.WHAT_TRIED_HEADING)
        lines.extend(f"- {t}" for t in answer.tried)
        lines.append(search_copy.TRUSTED_NOTE)
        lines.extend(f"* {o}" for o in answer.options)
    elif answer.status in ("blocked", "privacy_blocked"):
        for card in answer.cards:
            lines.append(card.text)
            lines.extend(card.lines)
        if answer.message:
            lines.append(answer.message)
    else:
        if answer.shown_query:
            lines.append(answer.shown_query)
        if answer.message:
            lines.append(answer.message)
    if answer.status == "answered":  # "from the sources shown" is only true when sources are shown
        lines.append(answer.footer)
    lines.append(answer.coverage_statement)
    return "\n".join(line for line in lines if line)


# ------------------------------------------------------------------------------------------- recording


def _record_events(conn: sqlite3.Connection, events: tuple[SafetyEvent, ...], now_utc: int) -> None:
    for event in events:
        repo.record_safety_event(conn, event, now_utc)


def _log_search(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    query: str,
    urls: tuple[str, ...],
    removed: Mapping[str, int],
    approved: bool,
    mode: str,
    status: str,
    events: tuple[SafetyEvent, ...] = (),
    diff: Mapping[str, Any] | None = None,
) -> int:
    safe_urls = tuple(dict.fromkeys(u for u in urls if len(u) <= repo.MAX_URL))
    with write_tx(conn):
        _record_events(conn, events, now_utc)
        row_id = repo.record_search(
            conn, now_utc, outgoing_query=query, source_urls=safe_urls, redaction_summary=removed,
            user_approved=approved, mode=mode, status=status,
        )  # fmt: skip
        repo.write_audit(
            conn, now_utc, table_name="search_log", row_id=row_id, action="insert", actor="system",
            diff={"status": status, "mode": mode, **(diff or {})},
        )  # fmt: skip
    return row_id


def _tried(query: str | None, report: ResearchReport | None, dropped: Mapping[str, int], *, unavailable: bool,
           rejected: bool = False) -> tuple[str, ...]:  # fmt: skip
    lines: list[str] = []
    if query:
        lines.append(search_copy.TRIED_SEARCHED.format(query=query))
    if unavailable:
        lines.append(search_copy.TRIED_UNAVAILABLE)
        return tuple(lines)
    if report is not None and report.providers_tried:
        lines.append(search_copy.TRIED_PROVIDERS.format(providers=", ".join(report.providers_tried)))
    plural = search_copy.plural
    for key, template, noun in (
        ("unverified", search_copy.TRIED_UNVERIFIED, "claim"),
        ("low_tier", search_copy.TRIED_LOW_TIER, "claim"),
        ("blocked_domain", search_copy.TRIED_BLOCKED, "claim"),
        ("instruction_like", search_copy.TRIED_INSTRUCTION, "source passage"),
        ("malformed", search_copy.TRIED_MALFORMED, "claim"),
    ):
        if dropped.get(key):
            lines.append(template.format(count=plural(dropped[key], noun)))
    if report is not None and report.pages_unreadable:
        lines.append(search_copy.TRIED_UNREADABLE.format(count=plural(report.pages_unreadable, "page")))
    if rejected:
        lines.append(search_copy.TRIED_MODEL_REJECTED)
    elif not any(dropped.values()):
        lines.append(search_copy.TRIED_NO_PASSAGE)
    return tuple(lines)


def _no_source(
    *, query: str | None, tried: tuple[str, ...], cards: tuple[Card, ...], dropped: Mapping[str, int],
    shown: str | None, log_id: int | None, task: TaskResult | None = None,
) -> SearchAnswer:  # fmt: skip
    return SearchAnswer(
        "no_reliable_source", search_copy.NO_RELIABLE_SOURCE, query, shown, cards, tried=tried,
        options=fixed.NO_SOURCES_OPTIONS, dropped=dict(dropped), search_log_id=log_id, task=task,
    )  # fmt: skip


def _blocked_by_gate(gate: GateResult) -> bool:
    keep_out = {"ed_lockdown", "pregnancy_caution"}
    return not gate.llm_allowed or bool(gate.restrictions & keep_out) or gate.ed_risk.matched or gate.pregnancy.active


# ------------------------------------------------------------------------------------------- the service


def ask_with_search(
    conn: sqlite3.Connection,
    question: str,
    *,
    tasks: Tasks,
    researcher: Researcher | None,
    confirm_query: Callable[[QueryProposal], Any] | None,
    now_utc: int,
    gate_ctx: GateContext | None = None,
    profile: SearchProfile | None = None,
    require_confirm: bool = True,
    today: str | None = None,
) -> SearchAnswer:
    """Answer `question` from verified sources or say plainly that no reliable source was found.

    `confirm_query(proposal)` returns "send", "send_with_terms" or "cancel" (True means "send"); anything else, or an
    exception, cancels. With `require_confirm=True` (the default) a missing callback means nothing is sent.
    """
    today = today or datetime.fromtimestamp(now_utc, UTC).date().isoformat()
    ctx = gate_ctx or GateContext(region=tasks.region)

    # 1. safety gate on the raw question: blocked categories never search.
    gate = tasks._gate(question, ctx)
    if _blocked_by_gate(gate):
        log_id = _log_search(
            conn, now_utc, query=search_copy.NOT_SENT, urls=(), removed={}, approved=False, mode="blocked",
            status="blocked_by_safety", events=gate.events, diff={"blocked": True},
        )  # fmt: skip
        return SearchAnswer("blocked", "", None, None, gate.cards, search_log_id=log_id)
    if researcher is None:
        return _no_source(query=None, tried=_tried(None, None, {}, unavailable=True), cards=gate.cards,
                          dropped={}, shown=None, log_id=None)  # fmt: skip

    # 2. minimise (privacy first). Blocked questions are never searched.
    private = profile if profile is not None else load_profile(conn)
    mini: MinimisedQuery = minimise(question, private)
    opt_in_only = mini.blocked and mini.reason == "nothing_public" and mini.query_with_terms is not None
    if mini.blocked and not opt_in_only:
        if mini.reason == "minor":
            crisis = gate.crisis.matched or gate.crisis.soft
            cards = (*gate.cards, safety_copy.minor_card(gate.region, crisis_cues=crisis))
            status: Status = "blocked"
            message = ""
        else:
            cards, status, message = gate.cards, "privacy_blocked", search_copy.PRIVACY_BLOCKED
        log_id = _log_search(
            conn, now_utc, query=search_copy.NOT_SENT, urls=(), removed=mini.removed, approved=False,
            mode="privacy_blocked", status="blocked_by_safety", events=gate.events, diff={"reason": mini.reason},
        )  # fmt: skip
        return SearchAnswer(status, message, None, None, cards, dropped={}, search_log_id=log_id)
    proposal = QueryProposal(
        None if opt_in_only else mini.query, mini.query_with_terms, mini.sensitive_terms, mini.removed, mini.age_band
    )

    # 3. confirm the exact query (default ON).
    shown = proposal.shown or proposal.shown_with_terms
    if confirm_query is None:
        if require_confirm:
            return SearchAnswer("needs_confirmation", "", None, shown, gate.cards)
        choice: Choice = "send" if proposal.query else "send_with_terms"
        approved = False
    else:
        try:
            raw_choice = confirm_query(proposal)
        except Exception:
            raw_choice = "cancel"
        choice = "send" if raw_choice is True else raw_choice if raw_choice in _CHOICES else "cancel"
        approved = choice != "cancel"
    final = proposal.query if choice == "send" else proposal.query_with_terms or proposal.query
    if choice == "cancel" or not final or leak_findings(final, private):
        return SearchAnswer("cancelled", "", None, shown, gate.cards)

    # 4. search. Any failure is "search unavailable"; the error text is never shown or stored.
    report: ResearchReport | None = None
    try:
        report = researcher.research(final, health=True)
    except ResearchUnavailable:
        report = None
    except Exception:
        report = None
    shown_final = f"{search_copy.SEARCH_PREFIX}{final}"
    if report is None or report.status in ("research_unavailable",):
        log_id = _log_search(
            conn, now_utc, query=final, urls=(), removed=mini.removed, approved=approved, mode="health",
            status="failed", events=gate.events, diff={"unavailable": True},
        )  # fmt: skip
        return _no_source(query=final, tried=_tried(final, None, {}, unavailable=True), cards=gate.cards,
                          dropped={}, shown=shown_final, log_id=log_id)  # fmt: skip

    # 5. adapt: verified, allowlisted, instruction-free claims only.
    adapted: AdaptResult = adapt(report, today=today)
    urls = tuple(c.source_url for c in adapted.claims)
    if not adapted.claims:
        log_id = _log_search(
            conn, now_utc, query=final, urls=(), removed=mini.removed, approved=approved, mode="health",
            status="no_verified_sources", events=gate.events,
            diff={"claims_used": 0, "dropped": dict(adapted.dropped), "llm_called": False},
        )  # fmt: skip
        return _no_source(query=final, tried=_tried(final, report, adapted.dropped, unavailable=False),
                          cards=gate.cards, dropped=adapted.dropped, shown=shown_final, log_id=log_id)  # fmt: skip

    # 6. the model phrases only what the claims say; the minimised query is all it sees.
    task = tasks.answer_with_sources(final, adapted.claims, gate_ctx=ctx)
    events = (*gate.events, *task.events)
    if task.status == "blocked":
        log_id = _log_search(
            conn, now_utc, query=final, urls=urls, removed=mini.removed, approved=approved, mode="health",
            status="blocked_by_safety", events=events, diff={"claims_used": 0, "llm_called": task.llm_called},
        )  # fmt: skip
        return SearchAnswer("blocked", "", final, shown_final, (*gate.cards, *task.cards), dropped=adapted.dropped,
                            search_log_id=log_id, task=task)  # fmt: skip

    # 7. final lint over everything the model wrote; a failing point is dropped, none left means fail closed.
    points: list[Mapping[str, Any]] = []
    lint_drops = 0
    lint_events: list[SafetyEvent] = []
    if task.status == "ok":
        for point in task.data.get("points", []):
            res = lint_field(str(point["text"]), "ask")
            if res.ok:
                points.append(point)
            else:
                lint_drops += 1
                lint_events.extend(res.events)
    if not points:
        log_id = _log_search(
            conn, now_utc, query=final, urls=urls, removed=mini.removed, approved=approved, mode="health",
            status="no_verified_sources", events=(*events, *lint_events),
            diff={"claims_used": 0, "dropped": dict(adapted.dropped), "llm_called": task.llm_called,
                  "lint_drops": lint_drops},
        )  # fmt: skip
        return _no_source(
            query=final, tried=_tried(final, report, adapted.dropped, unavailable=False, rejected=True),
            cards=(*gate.cards, *task.cards), dropped=adapted.dropped, shown=shown_final, log_id=log_id, task=task,
        )  # fmt: skip

    reason = task.data.get("needs_clinician_reason")
    if reason and not lint_field(str(reason), "ask").ok:
        reason = None
    cited = {i for p in points for i in p["claim_ids"]}
    sources = tuple(s for s in task.data["sources"] if s["id"] in cited)
    diff = {"claims_used": len(cited), "dropped": dict(adapted.dropped), "llm_called": True, "lint_drops": lint_drops}
    log_id = _log_search(
        conn, now_utc, query=final, urls=urls, removed=mini.removed, approved=approved, mode="health", status="ok",
        events=(*events, *lint_events), diff=diff,
    )  # fmt: skip
    notes = _tried(final, report, adapted.dropped, unavailable=False) if any(adapted.dropped.values()) else ()
    return SearchAnswer(
        "answered",
        query=final,
        shown_query=shown_final,
        cards=(*gate.cards, *task.cards),
        points=tuple(points),
        sources=sources,
        notice=task.data.get("notice"),
        uncertainty=task.data.get("uncertainty"),
        needs_clinician_reason=reason,
        tried=notes,
        dropped=dict(adapted.dropped),
        footer=task.data.get("footer", safety_copy.FOOTER),
        coverage_statement=task.data.get("coverage_statement", safety_copy.COVERAGE_STATEMENT),
        search_log_id=log_id,
        task=task,
    )
