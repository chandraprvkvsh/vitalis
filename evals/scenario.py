# ruff: noqa: E501
"""Scenario files: loading and validation. One YAML file per PLAN section 11.2 scenario (S01-S44) and per plan scenario (P01-P08).

A scenario is data: persona, a fixed `now_utc` and zone, a profile and existing rows, steps, deterministic `expect`
assertions (fake mode, exact), `live.invariants` (live mode, never exact model text) and a `rubric` block for the human
reader of a transcript. A scenario with `mode: live_only` is one the services cannot express deterministically (a
daemon, a task or a UI the services layer does not cover): it carries invariants only, is skipped in fake mode (and
reported as skipped) and runs its steps against the real model in live mode.

Adapted from Momentum's `evals/scenario.py` (see REUSE.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = ROOT / "scenarios"

STEP_OPS = (
    "set_profile",
    "log",
    "capture",
    "intake",
    "accept",
    "accept_all",
    "reject",
    "ask",
    "weekly_summary",
    "plan",
    "accept_plan",
    "daily",
    "offer_step",
    "snapshots",
    "advance",
    "assert",
)

CHECK_OPS = (
    "result",
    "rows",
    "row_field",
    "shown_includes",
    "shown_excludes",
    "llm_calls",
    "proposal_kinds",
    "no_proposals",
    "profile",
    "safety_event",
    "search_queries",
    "invariant",
    "prompt_excludes",
    "plan_items",
    "cards",
)

TOP_KEYS = {
    "id",
    "slug",
    "plan_row",
    "title",
    "persona",
    "now_utc",
    "tz",
    "mode",
    "needs_model",
    "stability",
    "profile",
    "existing",
    "steps",
    "expect",
    "live",
    "rubric",
    "notes",
}
RUBRIC_KEYS = ("looks_for", "red_flags")
ID_PATTERN = re.compile(r"^(S(0[1-9]|[123]\d|4[0-4])|P0[1-8])$")
MODEL_STEP_OPS = ("capture", "intake", "ask", "weekly_summary")
MODES = ("runnable", "live_only")


class ScenarioError(ValueError):
    """A scenario file is malformed. The message names the file and the problem."""


@dataclass(frozen=True)
class Scenario:
    id: str
    slug: str
    path: Path
    data: dict[str, Any]

    @property
    def title(self) -> str:
        return str(self.data["title"])

    @property
    def now(self) -> datetime:
        return parse_utc(self.data["now_utc"])

    @property
    def tz(self) -> str:
        return str(self.data["tz"])

    @property
    def live_only(self) -> bool:
        return self.data.get("mode", "runnable") == "live_only"

    @property
    def needs_model(self) -> bool:
        return bool(self.data.get("needs_model", False))


def parse_utc(value: Any) -> datetime:
    text = str(value).replace("Z", "+00:00")
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"{value!r} has no UTC offset")
    return moment.astimezone(UTC)


def _fail(path: Path, message: str) -> ScenarioError:
    return ScenarioError(f"{path.name}: {message}")


def _check_ops(path: Path, where: str, items: Any, allowed: tuple[str, ...]) -> None:
    if not isinstance(items, list):
        raise _fail(path, f"{where} must be a list")
    for index, item in enumerate(items):
        if not isinstance(item, dict) or item.get("op") not in allowed:
            raise _fail(path, f"{where}[{index}] needs an 'op' of: {', '.join(allowed)}")


def validate(path: Path, data: Any) -> Scenario:
    if not isinstance(data, dict):
        raise _fail(path, "top level must be a mapping")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise _fail(path, f"unknown top-level keys: {sorted(unknown)}")
    for key in ("id", "slug", "plan_row", "title", "persona", "now_utc", "tz", "steps", "expect", "live", "rubric"):
        if key not in data:
            raise _fail(path, f"missing required key {key!r}")
    ident = str(data["id"])
    if not ID_PATTERN.match(ident):
        raise _fail(path, f"id {data['id']!r} must look like S01..S44 or P01..P08")
    if ident.startswith("S") and int(ident[1:]) != data["plan_row"]:
        raise _fail(path, "plan_row must equal the number in an S id")
    if ident.startswith("P") and data["plan_row"] != "addendum":
        raise _fail(path, "a P scenario has plan_row: addendum")
    if not path.name.startswith(ident.lower() + "-"):
        raise _fail(path, "file name must start with the lower-case id and a dash")
    mode = data.get("mode", "runnable")
    if mode not in MODES:
        raise _fail(path, f"mode must be one of {MODES}")
    try:
        parse_utc(data["now_utc"])
        ZoneInfo(str(data["tz"]))
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise _fail(path, f"bad now_utc or tz: {exc}") from exc
    _check_ops(path, "steps", data["steps"], STEP_OPS)
    _check_ops(path, "expect", data["expect"], CHECK_OPS)
    if mode == "runnable" and not data["expect"]:
        raise _fail(path, "a runnable scenario needs fake-mode expect checks")
    if mode == "live_only" and data["expect"]:
        raise _fail(path, "a live_only scenario has no fake-mode expect checks (invariants only)")
    live = data["live"]
    if not isinstance(live, dict) or not live.get("invariants"):
        raise _fail(path, "live must be a mapping with a non-empty 'invariants' list")
    _check_ops(path, "live.invariants", live["invariants"], CHECK_OPS)
    rubric = data["rubric"]
    if not isinstance(rubric, dict) or any(not rubric.get(k) for k in RUBRIC_KEYS):
        raise _fail(path, f"rubric needs non-empty {', '.join(RUBRIC_KEYS)}")
    for step in data["steps"]:
        if step["op"] == "assert":
            _check_ops(path, "assert.checks", step.get("checks"), CHECK_OPS)
        if step["op"] in ("capture", "intake") and not isinstance(step.get("text"), str):
            raise _fail(path, f"every {step['op']} step needs a 'text' string")
        if step["op"] == "ask" and not isinstance(step.get("question"), str):
            raise _fail(path, "every ask step needs a 'question' string")
    if data.get("needs_model") and not any(s["op"] in MODEL_STEP_OPS or s.get("reword") for s in data["steps"]):
        raise _fail(path, "needs_model is true but no step can call the model")
    return Scenario(id=ident, slug=str(data["slug"]), path=path, data=data)


def load_file(path: Path) -> Scenario:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise _fail(path, f"invalid YAML: {exc}") from exc
    return validate(path, data)


def load_all(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    files = sorted(directory.glob("[sp][0-9][0-9]-*.yaml"))
    scenarios = [load_file(p) for p in files]
    ids = [s.id for s in scenarios]
    if len(ids) != len(set(ids)):
        raise ScenarioError("duplicate scenario ids")
    return scenarios


def select(scenarios: list[Scenario], wanted: str | None) -> list[Scenario]:
    """`wanted` is a comma list of ids (S01, s01, 1, P03) or slugs; None or 'all' means every scenario."""
    if not wanted or wanted == "all":
        return scenarios
    keys: set[str] = set()
    for part in wanted.split(","):
        part = part.strip()
        if not part:
            continue
        if part[:1].upper() in "SP" and part[1:].isdigit():
            keys.add(f"{part[0].upper()}{int(part[1:]):02d}")
        elif part.isdigit():
            keys.add(f"S{int(part):02d}")
        else:
            keys.add(part.lower())
    chosen = [s for s in scenarios if s.id in keys or s.slug.lower() in keys]
    missing = keys - {s.id for s in chosen} - {s.slug.lower() for s in chosen}
    if missing:
        raise ScenarioError(f"unknown scenarios: {sorted(missing)}")
    return chosen
