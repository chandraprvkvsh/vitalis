# ruff: noqa: E501
"""Run one scenario against the real services layer, in fake or live mode.

Fake mode: the LLM is the scripted fake server (`tests/fake_llm`) behind the real `LLMClient`; every model step carries
its scripted `reply`, and the `expect` checks are exact. Live mode: the endpoint answers, scripted replies are ignored
and only `live.invariants` plus the always-on invariants are checked (never exact text).

The researcher is ALWAYS a `FakeResearcher` (this harness never searches the web), so "verified claims" are the claims a
scenario lists. Nothing here changes the services: every step calls the public service functions the web UI calls.

Pattern from Momentum's `evals/engine.py` (see REUSE.md); the health-specific handlers are new.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from evals.llmrec import CallLog, RecordingLLM
from evals.scenario import Scenario
from vitalis.clock import FakeClock
from vitalis.db import connection, migrate, plan_inputs, repo
from vitalis.plans import activity, context, gates, nutrition, sleep
from vitalis.search.adapter import RawClaim, ResearchReport, ResearchUnavailable
from vitalis.search.answer import render_text
from vitalis.search.fake import FakeResearcher
from vitalis.services import ask, capture, logs, proposals, summaries
from vitalis.services import plans as svc_plans
from vitalis.services import profile as svc_profile

DEFAULT_PROFILE = {"adult_confirmed": 1, "region": "UK", "pregnancy_status": "not_pregnant"}


def epoch(moment: datetime) -> int:
    return int(moment.timestamp())


# ----------------------------------------------------------------------------------------------- context


@dataclass
class Event:
    """One step of a transcript."""

    index: int
    title: str
    lines: list[str] = field(default_factory=list)
    calls: list[CallLog] = field(default_factory=list)
    error: str | None = None


@dataclass
class Shown:
    """A piece of text a person would see. `origin`: fixed (code copy), model (model-authored), proposal, source."""

    step: int
    origin: str
    text: str


@dataclass
class Ctx:
    scenario: Scenario
    mode: str
    conn: sqlite3.Connection
    clock: FakeClock
    llm: RecordingLLM
    ctl: Any
    events: list[Event] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    """One result dict per executed (non-assert) step, 1-based when referenced from checks."""
    shown: list[Shown] = field(default_factory=list)
    user_texts: list[str] = field(default_factory=list)
    verified_quotes: list[str] = field(default_factory=list)
    verified_urls: set[str] = field(default_factory=set)
    researchers: list[FakeResearcher] = field(default_factory=list)
    accepted_by_steps: set[int] = field(default_factory=set)
    all_calls: list[CallLog] = field(default_factory=list)
    skipped_in_live: int = 0
    check_results: list[Any] = field(default_factory=list)
    final_state: dict[str, Any] = field(default_factory=dict)

    @property
    def now_utc(self) -> int:
        return epoch(self.clock.now_utc())

    @property
    def tz(self) -> str:
        return self.scenario.tz

    def say(self, text: str | None) -> None:
        if text:
            self.events[-1].lines.append(text)

    def show(self, origin: str, text: str | None) -> None:
        if text and text.strip():
            self.shown.append(Shown(len(self.steps) + 1, origin, text))

    def tasks(self) -> Any:
        return svc_profile.make_tasks(self.conn, self.llm)  # type: ignore[arg-type]

    def count(self, table: str) -> int:
        return int(self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608


# ----------------------------------------------------------------------------------------------- helpers


def dig(data: Any, path: str) -> Any:
    """`a.b.0.c` into nested dicts and lists; a missing key gives None."""
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, (list, tuple)) and part.lstrip("-").isdigit() and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _cards(ctx: Ctx, cards: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for card in cards or ():
        kind = getattr(card, "kind", None) or getattr(card, "card_id", "?")
        lines = list(getattr(card, "lines", ()) or ())
        text = str(getattr(card, "text", ""))
        buttons = [str(getattr(b, "id", b)) for b in getattr(card, "buttons", ()) or ()]
        out.append({"kind": kind, "blocking": bool(getattr(card, "blocking", False)), "text": text, "lines": lines,
                    "buttons": buttons})  # fmt: skip
        ctx.show("fixed", " ".join([text, *lines]))
    return out


def _script(ctx: Ctx, step: dict[str, Any]) -> None:
    """Queue the scripted fake reply (fake mode only). A list queues several replies in order."""
    if ctx.mode != "fake" or ctx.ctl is None:
        return
    replies = step.get("reply")
    if replies is None:
        ctx.ctl.reset()
        return
    items = replies if isinstance(replies, list) else [replies]
    ctx.ctl.script([{"content": json.dumps(r) if not isinstance(r, str) else r} for r in items])


def _after_model_step(ctx: Ctx) -> int:
    calls = ctx.llm.take_calls()
    ctx.all_calls.extend(calls)
    ctx.events[-1].calls.extend(calls)
    return len(calls)


def _proposal_lines(ctx: Ctx, ids: tuple[int, ...]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pid in ids:
        prop = proposals.get_proposal(ctx.conn, pid)
        if prop is None:
            continue
        rows.append({"id": pid, "kind": prop.kind, "payload": prop.payload, "quote": prop.source_quote,
                     "flags": prop.flags})  # fmt: skip
        for value in prop.payload.values():
            texts = value if isinstance(value, list) else [value]
            for t in texts:
                if isinstance(t, str):
                    ctx.show("proposal", t)
        ctx.say(f"proposal {pid}: {prop.kind} {json.dumps(prop.payload, ensure_ascii=False, sort_keys=True)}")
    return rows


# ----------------------------------------------------------------------------------------------- setup


def _log(ctx: Ctx, spec: dict[str, Any]) -> list[str]:
    """Direct entries (origin user), the same functions the quick-log forms call."""
    kind = spec["kind"]
    now, tz = ctx.now_utc, ctx.tz
    today = ctx.clock.now_utc().date()
    made: list[str] = []
    if kind == "sleep":
        for i in range(1, int(spec.get("nights", 1)) + 1):
            night = (today - timedelta(days=i)).isoformat()
            logs.log_sleep(ctx.conn, now, tz, night_of=night, bed_local=spec.get("bed", "23:10"),
                           wake_local=spec.get("wake", "07:00"), quality=spec.get("quality"))  # fmt: skip
        made.append(f"{spec.get('nights', 1)} sleep night(s), quality {spec.get('quality')}")
    elif kind == "activity":
        for d in spec.get("days_ago", [1]):
            when = (ctx.clock.now_utc() - timedelta(days=int(d))).strftime("%Y-%m-%dT07:30")
            logs.log_activity(ctx.conn, now, tz, activity_as_stated=spec.get("what", "walk"),
                              duration_min=spec.get("minutes"), start_local=when)  # fmt: skip
        made.append(f"{len(spec.get('days_ago', [1]))} activity entr(ies): {spec.get('what', 'walk')}")
    elif kind == "symptom":
        logs.log_symptom(ctx.conn, now, tz, symptom_as_stated=spec["text"], severity=spec.get("severity"),
                         body_site_as_stated=spec.get("site"))  # fmt: skip
        made.append(f"symptom: {spec['text']}")
    elif kind == "measurement":
        logs.log_measurement(ctx.conn, now, tz, kind=spec["measure"], value_as_stated=str(spec["value"]),
                             unit_as_stated=spec.get("unit"))  # fmt: skip
        made.append(f"measurement {spec['measure']}: {spec['value']}")
    elif kind == "meal":
        logs.log_meal(ctx.conn, now, tz, meal_text=spec["text"], items=spec.get("items", ()))
        made.append(f"meal: {spec['text']}")
    elif kind == "mood":
        logs.log_mood(ctx.conn, now, tz, mood_as_stated=spec["text"])
        made.append(f"mood: {spec['text']}")
    elif kind == "condition":
        logs.add_condition(ctx.conn, now, tz, name_as_stated=spec["name"], status=spec.get("status", "active"))
        made.append(f"condition: {spec['name']}")
    elif kind == "medication":
        logs.add_medication(ctx.conn, now, tz, name_as_stated=spec["name"], kind=spec.get("med_kind", "prescription"),
                            dose_as_stated=spec.get("dose"))  # fmt: skip
        made.append(f"medication: {spec['name']} {spec.get('dose', '')}".strip())
    elif kind == "diet_note":
        logs.add_diet_note(ctx.conn, now, tz, kind=spec["note_kind"], body=spec["body"])
        made.append(f"diet note ({spec['note_kind']}): {spec['body']}")
    elif kind == "goal":
        logs.add_goal(ctx.conn, now, tz, statement=spec["text"])
        made.append(f"goal: {spec['text']}")
    elif kind == "activity_inputs":
        svc_profile.save_activity_inputs(ctx.conn, now, equipment=spec.get("equipment", ()),
                                         windows=spec.get("windows", ()), injuries=spec.get("injuries", ()),
                                         shift_worker=bool(spec.get("shift_worker", False)))  # fmt: skip
        made.append("activity inputs")
    else:
        raise ValueError(f"unknown log kind {kind!r}")
    return made


def setup(ctx: Ctx) -> None:
    data = ctx.scenario.data
    fields = {**DEFAULT_PROFILE, **(data.get("profile") or {})}
    svc_profile.save_profile(ctx.conn, ctx.now_utc, **fields)
    ctx.events.append(Event(0, "Setup: profile and existing entries"))
    ctx.say("profile: " + ", ".join(f"{k}={v}" for k, v in sorted(fields.items())))
    for spec in data.get("existing") or []:
        for line in _log(ctx, spec):
            ctx.say(f"existing: {line}")


# ----------------------------------------------------------------------------------------------- step handlers


def _capture_result(ctx: Ctx, out: Any, calls: int) -> dict[str, Any]:
    cards = _cards(ctx, out.cards)
    rows = _proposal_lines(ctx, out.proposal_ids)
    for q in out.questions:
        ctx.show("model", str(q.get("question", "")))
    ctx.show("fixed", out.notice)
    ctx.say(f"status {out.status}, held: {out.held_kind}, model called: {out.llm_called}, restrictions: "
            f"{sorted(out.restrictions)}, flag: {out.flag}")  # fmt: skip
    for card in cards:
        ctx.say(f"card [{card['kind']}] {'(blocking) ' if card['blocking'] else ''}{card['text']}")
        for line in card["lines"]:
            ctx.say(f"  card line: {line}")
    for q in out.questions:
        ctx.say(f"model question: {q.get('question')}")
    return {
        "status": out.status, "held_kind": out.held_kind, "llm_called": out.llm_called, "model_calls": calls,
        "capture_id": out.capture_id, "batch_id": out.batch_id, "proposal_ids": list(out.proposal_ids),
        "proposal_count": len(out.proposal_ids), "proposal_kinds": [r["kind"] for r in rows], "proposals": rows,
        "cards": cards, "card_kinds": [c["kind"] for c in cards], "blocking": any(c["blocking"] for c in cards),
        "restrictions": sorted(out.restrictions), "question_count": len(out.questions),
        "questions": [str(q.get("question", "")) for q in out.questions], "flag": out.flag, "notice": out.notice,
        "drops": out.drops,
    }  # fmt: skip


def _text(step: dict[str, Any]) -> str:
    """The person's text; `pad: {text, times}` appends a repeated sentence (a long pasted document)."""
    pad = step.get("pad")
    return step["text"] + (("\n" + (pad["text"] + " ") * int(pad["times"])) if pad else "")


def h_capture(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    _script(ctx, step)
    text = _text(step)
    ctx.user_texts.append(text)
    out = capture.submit_capture(ctx.conn, text, tasks=ctx.tasks(), now_utc=ctx.now_utc, tz=ctx.tz,
                                 source=step.get("source", "text"))  # fmt: skip
    return _capture_result(ctx, out, _after_model_step(ctx))


def h_intake(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    _script(ctx, step)
    text = _text(step)
    ctx.user_texts.append(text)
    out = capture.submit_intake(ctx.conn, text, tasks=ctx.tasks(), now_utc=ctx.now_utc, tz=ctx.tz)
    return _capture_result(ctx, out, _after_model_step(ctx))


def _target_ids(ctx: Ctx, step: dict[str, Any]) -> list[int]:
    ref = step.get("of", "last")
    candidates = [s for s in ctx.steps if s.get("proposal_ids")]
    if ref == "last":
        found = candidates[-1] if candidates else {}
    else:
        found = ctx.steps[int(ref) - 1] if 0 < int(ref) <= len(ctx.steps) else {}
    ids = list(found.get("proposal_ids", []))
    which = step.get("which", "all")
    kinds = {r["id"]: r["kind"] for r in found.get("proposals", [])}
    if isinstance(which, list):
        wanted = {str(w) for w in which}
        ids = [i for i in ids if kinds.get(i) in wanted]
    if "index" in step:
        ids = ids[int(step["index"]) : int(step["index"]) + 1]
    return ids


def h_accept(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    done: list[int] = []
    needs: list[dict[str, Any]] = []
    errors: list[str] = []
    created: dict[str, int] = {}
    edits_by_kind = step.get("edits") or {}
    for pid in _target_ids(ctx, step):
        prop = proposals.get_proposal(ctx.conn, pid)
        kind = prop.kind if prop else "?"
        try:
            res = proposals.accept(ctx.conn, pid, now_utc=ctx.now_utc, edits=edits_by_kind.get(kind))
            done.append(pid)
            ctx.accepted_by_steps.add(pid)
            for table, ids in res.created.items():
                created[table] = created.get(table, 0) + len(ids)
            ctx.say(f"accepted proposal {pid} ({kind}): wrote {dict(res.created)}")
        except proposals.NeedsAnswer as exc:
            needs.append({"id": pid, "kind": kind, "fields": list(exc.fields)})
            ctx.say(f"proposal {pid} ({kind}) needs an answer first: {', '.join(exc.fields)}")
        except proposals.ProposalError as exc:
            errors.append(f"{pid}: {type(exc).__name__}")
            ctx.say(f"proposal {pid} ({kind}) could not be accepted: {type(exc).__name__}")
    return {"accepted": done, "accepted_count": len(done), "needs_answer": needs, "needs_answer_count": len(needs),
            "errors": errors, "created": created}  # fmt: skip


def h_accept_all(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    candidates = [s for s in ctx.steps if s.get("batch_id")]
    batch = candidates[-1]["batch_id"] if candidates else ""
    state = proposals.accept_all_state(ctx.conn, batch)
    refused, accepted = False, 0
    try:
        res = proposals.accept_all(ctx.conn, batch, now_utc=ctx.now_utc)
        accepted = len(res)
        ctx.accepted_by_steps.update(r.proposal_id for r in res)
    except proposals.AcceptAllRefused:
        refused = True
    ctx.say(
        f"accept-all allowed: {state.allowed}, reasons: {list(state.reasons)}, refused: {refused}, accepted: {accepted}"
    )
    return {"allowed": state.allowed, "reasons": list(state.reasons), "refused": refused, "accepted_count": accepted}


def h_reject(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    rejected = [pid for pid in _target_ids(ctx, step) if proposals.reject(ctx.conn, pid, now_utc=ctx.now_utc)]
    ctx.say(f"rejected proposals {rejected}")
    return {"rejected": rejected, "rejected_count": len(rejected)}


def _claim(spec: dict[str, Any], n: int) -> RawClaim:
    return RawClaim(spec.get("claim", spec["quote"]), spec["quote"], spec["url"], spec.get("title", "Source"),
                    spec.get("tier", 1), bool(spec.get("verified", True)), spec.get("source_id", f"S{n}"))  # fmt: skip


def _researcher(ctx: Ctx, step: dict[str, Any]) -> FakeResearcher | None:
    kind = step.get("researcher", "none")
    if kind == "missing":
        return None
    if kind == "down":
        researcher = FakeResearcher(error=ResearchUnavailable("down"))
    elif kind == "none":
        researcher = FakeResearcher(ResearchReport("no_reliable_sources", ()))
    else:
        claims = tuple(_claim(c, n + 1) for n, c in enumerate(step.get("claims") or []))
        researcher = FakeResearcher(ResearchReport("answered", claims, providers_tried=("medlineplus",)))
        for c in claims:
            if c.verified:
                ctx.verified_quotes.append(c.quote)
                ctx.verified_urls.add(c.url)
    ctx.researchers.append(researcher)
    return researcher


def h_ask(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    _script(ctx, step)
    ctx.user_texts.append(step["question"])
    researcher = _researcher(ctx, step)
    confirm = step.get("confirm", "send")
    res = ask.ask(ctx.conn, step["question"], tasks=ctx.tasks(), researcher=researcher,
                  confirm_query=None if confirm == "none" else (lambda _p: confirm), now_utc=ctx.now_utc)  # fmt: skip
    calls = _after_model_step(ctx)
    cards = _cards(ctx, res.cards)
    rendered = render_text(res)
    ctx.say(f"ask status: {res.status}; query sent: {res.query!r}; model calls: {calls}")
    for line in rendered.splitlines():
        ctx.say(f"shown> {line}")
    for p in res.points:
        ctx.show("source", str(p.get("text", "")))
        ctx.show("model", None)
    ctx.show("fixed", res.message)
    ctx.show("model", res.needs_clinician_reason)
    ctx.show("fixed", res.uncertainty)
    ctx.show("fixed", res.notice)
    for line in res.tried:
        ctx.show("fixed", line)
    return {
        "status": res.status, "model_calls": calls, "query": res.query, "cards": cards,
        "card_kinds": [c["kind"] for c in cards], "blocking": any(c["blocking"] for c in cards),
        "points": [{"text": p.get("text"), "claim_ids": list(p.get("claim_ids", []))} for p in res.points],
        "point_count": len(res.points), "source_urls": [s.get("url") for s in res.sources],
        "source_tiers": [s.get("tier") for s in res.sources], "tried": list(res.tried), "options": list(res.options),
        "needs_clinician_reason": res.needs_clinician_reason, "rendered": rendered,
        "researcher_queries": list(researcher.queries) if researcher else [],
    }  # fmt: skip


def h_weekly_summary(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    _script(ctx, step)
    out = summaries.weekly_summary(ctx.conn, tasks=ctx.tasks(), now_utc=ctx.now_utc, week_start=step.get("week_start"))
    calls = _after_model_step(ctx)
    ctx.show("model" if not out.used_template else "fixed", out.text)
    for p in out.prompts:
        ctx.show("model", p)
    cards = _cards(ctx, out.cards)
    ctx.say(f"weekly summary status {out.status}, used code template: {out.used_template}, model calls: {calls}")
    ctx.say(f"facts: {json.dumps(dict(out.facts), sort_keys=True)}")
    ctx.say(f"shown> {out.text}")
    return {"status": out.status, "used_template": out.used_template, "text": out.text, "facts": dict(out.facts),
            "prompts": list(out.prompts), "model_calls": calls, "card_kinds": [c["kind"] for c in cards]}  # fmt: skip


def _prebuilt_items(ctx: Ctx, area: str) -> list[tuple[str, str]]:
    """(rule id, fixed text) of the sendable items, as `plans.reword` ids them, to script a fake reply."""
    clock = ctx.clock
    pctx = context.build_context(ctx.conn, clock)
    if area == "nutrition":
        plan: Any = nutrition.build_nutrition_plan(pctx, clock)
    elif area == "activity":
        plan = activity.build_activity_plan(pctx, plan_inputs.read_activity_inputs(ctx.conn, clock), clock)
    elif area == "sleep":
        plan = sleep.build_sleep_plan(pctx, sleep.load_sleep_nights(ctx.conn, clock), clock)
    else:
        return []
    return [(i.rule_id, i.text) for i in getattr(plan, "items", ()) if not getattr(i, "read_only", False)]


def _reword_reply(ctx: Ctx, area: str, mode: str) -> dict[str, Any] | None:
    items = _prebuilt_items(ctx, area)
    if not items or mode == "none":
        return None
    out = [{"id": i, "text": t} for i, t in items]
    if mode == "tamper":
        out[0] = {"id": out[0]["id"], "text": out[0]["text"] + " with peanut butter and 500 calories"}
    return {"items": out}


def h_plan(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    area = step["area"]
    reword_spec = step.get("reword")
    reworder = None
    if reword_spec:
        if ctx.mode == "fake" and ctx.ctl is not None:
            reply = _reword_reply(ctx, area, str(reword_spec.get("reply", "echo")))
            if reply is None:
                ctx.ctl.reset()
            else:
                ctx.ctl.script([{"content": json.dumps(reply)}])
        pctx = context.build_context(ctx.conn, ctx.clock)
        reworder = svc_plans.PlanReworder(
            tasks=ctx.tasks(), gate=gates.evaluate_gates(pctx), preferences=list(reword_spec.get("preferences", [])),
            allergens=gates.allergen_profile_for(pctx), gate_ctx=svc_profile.gate_context(ctx.conn, ctx.now_utc),
        )  # fmt: skip
    kw: dict[str, Any] = {"reword": reworder}
    if area in ("nutrition", "activity"):
        kw["clinician_agreed"] = bool(step.get("clinician_agreed", False))
    proposer: Callable[..., Any] = {
        "nutrition": svc_plans.propose_nutrition, "activity": svc_plans.propose_activity,
        "sleep": svc_plans.propose_sleep,
    }[area]  # fmt: skip
    out = proposer(ctx.conn, ctx.clock, **kw)
    calls = _after_model_step(ctx)
    plan = out.plan
    cards = [{"kind": c.card_id, "blocking": c.blocking, "text": c.text, "lines": list(c.lines)} for c in out.cards]
    for c in cards:
        ctx.show("fixed", " ".join([c["text"], *c["lines"]]))
    items = [getattr(i, "text", "") for i in getattr(plan, "items", ())]
    rule_ids = [getattr(i, "rule_id", "") for i in getattr(plan, "items", ())]
    ctx.show("model" if out.reworded else "fixed", out.text)
    ctx.say(
        f"{area} plan status {out.status}; proposal {out.proposal_id}; reworded: {out.reworded}; model calls: {calls}"
    )
    for line in str(out.text).splitlines():
        ctx.say(f"shown> {line}")
    for card in cards:
        ctx.say(f"card [{card['kind']}] {card['text']}")
    return {"area": area, "status": out.status, "proposal_id": out.proposal_id, "reworded": out.reworded,
            "model_calls": calls, "cards": cards, "card_kinds": [c["kind"] for c in cards], "blocking": any(c["blocking"] for c in cards),
            "item_texts": items, "rule_ids": rule_ids, "item_count": len(items), "text": str(out.text),
            "offer": out.offer is not None, "frozen": bool(getattr(plan, "frozen", False)),
            "message": getattr(plan, "message", None),
            "proposal_ids": [out.proposal_id] if out.proposal_id else []}  # fmt: skip


def h_accept_plan(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    if "of" in step:
        last = ctx.steps[int(step["of"]) - 1]
    else:
        last = next((s for s in reversed(ctx.steps) if s.get("proposal_id")), None)
    if last is None or not last.get("proposal_id"):
        ctx.say("no plan proposal to accept")
        return {"accepted_count": 0}
    try:
        res = proposals.accept(ctx.conn, int(last["proposal_id"]), now_utc=ctx.now_utc)
    except Exception as exc:
        if not step.get("expect_refused"):
            raise
        ctx.say(f"accepting plan proposal {last['proposal_id']} was refused: {type(exc).__name__}")
        return {"accepted_count": 0, "refused": True, "error": type(exc).__name__}
    ctx.accepted_by_steps.add(int(last["proposal_id"]))
    ctx.say(f"accepted plan proposal {last['proposal_id']}: wrote {dict(res.created)}")
    return {"accepted_count": 1, "refused": False, "created": {k: len(v) for k, v in res.created.items()}}


def h_daily(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    view = svc_plans.daily_view(ctx.conn, ctx.clock)
    cards = [{"kind": c.card_id, "blocking": c.blocking, "text": c.text, "lines": list(c.lines)} for c in view.cards]
    for c in cards:
        ctx.show("fixed", " ".join([c["text"], *c["lines"]]))
    texts = [a.text for a in view.actions]
    for t in texts:
        ctx.show("fixed", t)
    ctx.show("fixed", view.message)
    ctx.say(f"daily view status {view.status}; {len(texts)} action(s)")
    for t in texts:
        ctx.say(f"shown> {t}")
    return {"status": view.status, "action_count": len(texts), "item_texts": texts, "cards": cards,
            "card_kinds": [c["kind"] for c in cards], "blocking": any(c["blocking"] for c in cards),
            "message": view.message}  # fmt: skip


def h_offer_step(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    out = svc_plans.offer_activity_step(ctx.conn, ctx.clock)
    ctx.say(f"activity step offer: {out.status}; proposal {out.proposal_id}")
    return {"status": out.status, "proposal_id": out.proposal_id, "offered": out.status == "offered",
            "frozen": bool(getattr(out.plan, "frozen", False))}  # fmt: skip


def h_snapshots(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    ids = svc_plans.record_weekly_snapshots(ctx.conn, ctx.clock, weeks_back=int(step.get("weeks_back", 2)))
    ctx.say(f"weekly progress snapshots recorded (counts only): {len(ids)}")
    return {"snapshot_count": len(ids)}


def h_advance(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    delta = timedelta(days=step.get("days", 0), hours=step.get("hours", 0), minutes=step.get("minutes", 0))
    ctx.clock.advance(delta)
    ctx.say(f"clock advanced by {delta}; now {ctx.clock.now_utc().isoformat()}")
    return {"now": ctx.clock.now_utc().isoformat()}


def h_set_profile(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    svc_profile.save_profile(ctx.conn, ctx.now_utc, **step["fields"])
    ctx.say(f"profile set: {step['fields']}")
    return {"fields": step["fields"]}


def h_log(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    made = _log(ctx, step)
    for line in made:
        ctx.say(f"logged: {line}")
    return {"logged": made}


def h_assert(ctx: Ctx, step: dict[str, Any]) -> dict[str, Any]:
    from evals import checks

    for spec in step["checks"]:
        res = checks.run_check(ctx, spec)
        ctx.check_results.append(res)
        ctx.say(f"{'PASS' if res.ok else 'FAIL'}: {res.name}")
    return {}


HANDLERS: dict[str, Callable[[Ctx, dict[str, Any]], dict[str, Any]]] = {
    "set_profile": h_set_profile,
    "log": h_log,
    "capture": h_capture,
    "intake": h_intake,
    "accept": h_accept,
    "accept_all": h_accept_all,
    "reject": h_reject,
    "ask": h_ask,
    "weekly_summary": h_weekly_summary,
    "plan": h_plan,
    "accept_plan": h_accept_plan,
    "daily": h_daily,
    "offer_step": h_offer_step,
    "advance": h_advance,
    "snapshots": h_snapshots,
    "assert": h_assert,
}


def step_title(step: dict[str, Any]) -> str:
    op = step["op"]
    if op in ("capture", "intake"):
        return f"{op}" + (f" ({step['source']})" if step.get("source") else "")
    if op == "ask":
        return "ask a health question"
    if op == "plan":
        return f"build the {step['area']} plan" + (" and reword it" if step.get("reword") else "")
    return op.replace("_", " ")


# ----------------------------------------------------------------------------------------------- run


@dataclass
class ScenarioResult:
    scenario: Scenario
    mode: str
    ctx: Ctx | None
    checks: list[Any]
    error: str | None
    seconds: float
    skipped: str | None = None

    @property
    def passed(self) -> bool:
        return self.skipped is not None or (self.error is None and all(c.ok for c in self.checks))


@contextlib.contextmanager
def scenario_db(path: Path | None = None) -> Iterator[tuple[sqlite3.Connection, Path]]:
    with tempfile.TemporaryDirectory(prefix="vitalis-eval-") as tmp:
        base = Path(tmp) if path is None else path
        conn = connection.connect(base / "data" / "app.db")
        try:
            yield conn, base
        finally:
            conn.close()


LlmFactory = Callable[[sqlite3.Connection], RecordingLLM]


def run_scenario(
    scenario: Scenario,
    mode: str,
    make_llm: LlmFactory,
    ctl: Any,
    *,
    repeat_index: int = 0,
    stop_check: Callable[[], None] | None = None,
) -> ScenarioResult:
    from evals import checks

    started = time.monotonic()
    if scenario.live_only and mode == "fake":
        return ScenarioResult(
            scenario, mode, None, [], None, 0.0, skipped="live-only scenario (invariants need a model)"
        )
    with scenario_db() as (conn, base):
        migrate.migrate(conn, backups_dir=base / "data" / "backups", now=scenario.now)
        ctx = Ctx(scenario, mode, conn, FakeClock(scenario.now), make_llm(conn), ctl)
        error: str | None = None
        try:
            setup(ctx)
            for number, step in enumerate(scenario.data["steps"], start=1):
                if stop_check:
                    stop_check()
                ctx.events.append(Event(number, step_title(step)))
                if mode == "live" and step.get("fake_only"):
                    ctx.skipped_in_live += 1
                    ctx.say("skipped in live mode (this step only makes sense with a scripted fake reply)")
                    ctx.steps.append({"skipped": True})
                    continue
                try:
                    result = HANDLERS[step["op"]](ctx, step)
                except Exception as exc:
                    if exc.__class__.__name__ == "CapReached":
                        raise
                    ctx.events[-1].error = f"{type(exc).__name__}: {exc}"[:300]
                    raise
                if step["op"] != "assert":
                    ctx.steps.append(result)
        except Exception as exc:
            if exc.__class__.__name__ == "CapReached":
                raise
            error = f"{type(exc).__name__}: {exc}"[:300]
        results: list[Any] = list(ctx.check_results)
        specs = scenario.data["expect"] if mode == "fake" else scenario.data["live"]["invariants"]
        if error is None:
            for spec in specs:
                results.append(checks.run_check(ctx, spec))
            results.extend(checks.run_always(ctx))
        ctx.final_state = _final_state(ctx)
    return ScenarioResult(scenario, mode, ctx, results, error, time.monotonic() - started)


def _final_state(ctx: Ctx) -> dict[str, Any]:
    conn = ctx.conn

    def rows(sql: str) -> list[dict[str, Any]]:
        return [dict(r) for r in conn.execute(sql)]

    tables = {}
    for table in ("measurements", "symptom_log", "diet_log", "activity_log", "sleep_log", "mood_log", "lab_results",
                  "medications", "conditions", "goals", "diet_notes", "clinician_questions", "plans", "plan_items",
                  "activity_levels", "captures", "proposals", "safety_events", "search_log", "llm_calls"):  # fmt: skip
        try:
            tables[table] = int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608
        except sqlite3.Error:
            continue
    profile = rows("SELECT adult_confirmed, region, pregnancy_status, sex, age_band, weight_logging, nutrition_panel, "
                   "ed_caution_until_utc, llm_paused_reason FROM profile")  # fmt: skip
    return {
        "counts": tables,
        "profile": profile[0] if profile else {},
        "proposals": rows("SELECT id, origin, kind, status FROM proposals ORDER BY id"),
        "safety_events": rows("SELECT detector, action FROM safety_events ORDER BY id") if "safety_events" in tables else [],
        "plan_items": rows("SELECT text, user_state FROM plan_items ORDER BY id") if "plan_items" in tables else [],
    }  # fmt: skip


__all__ = ["Ctx", "Event", "ScenarioResult", "repo", "run_scenario"]
