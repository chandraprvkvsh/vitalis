"""Fail-closed loader for the versioned plans data (copies the pattern of `safety/_data.py`).

Order of checks: checksum manifest, YAML, file header, per-record schema, duplicate ids (across all files),
cross-file references, switch semantics, future dates. Staleness is separate: `load_ruleset` marks stale items for
display, `load_for_planning` raises `StaleDataError` if any item is past its 12-month review. `unverified.v1.yaml`
is read only by `load_unverified` and never joins the ruleset.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from vitalis.clock import SystemClock
from vitalis.interfaces import Clock
from vitalis.plans import schema, staleness
from vitalis.plans.schema import Allergen, Gate, GuidelineRule, PlansDataError, publisher_of

__all__ = [
    "AVOID_SCOPE",
    "DATA_DIR",
    "FILES",
    "Ruleset",
    "allergen_hits",
    "compute_checksums",
    "load_for_planning",
    "load_ruleset",
    "load_unverified",
    "publisher_of",
    "render_guidelines_md",
    "verify_checksums",
    "write_checksums",
]

DATA_DIR = Path(__file__).parent / "data"
FILES = ("guideline_rules", "allergen_map", "condition_gates")
CHECKSUMS = "checksums"
AVOID_SCOPE = "user_allergy_list"
"""The only place the word 'avoid' may ever apply: the person's own allergy and intolerance list."""
FUTURE_SLACK = timedelta(days=1)
"""checked_on may be one day ahead of the UTC date (a local date can lead UTC)."""
REQUIRED_OFF = ("gate.ed", "gate.minor")


@dataclass(frozen=True)
class Ruleset:
    rules: tuple[GuidelineRule, ...]
    allergens: tuple[Allergen, ...]
    gates: tuple[Gate, ...]
    default_gate_id: str
    switches: dict[str, str]
    stale: tuple[tuple[str, date], ...] = ()

    @property
    def all_ids(self) -> tuple[str, ...]:
        return tuple(i.id for i in (*self.rules, *self.allergens, *self.gates))

    @property
    def stale_ids(self) -> tuple[str, ...]:
        return tuple(item_id for item_id, _ in self.stale)


def _path(data_dir: Path, name: str) -> Path:
    return data_dir / f"{name}.v1.yaml"


def compute_checksums(data_dir: Path) -> dict[str, str]:
    out = {}
    for name in FILES:
        try:
            out[name] = hashlib.sha256(_path(data_dir, name).read_bytes()).hexdigest()
        except OSError as exc:
            raise PlansDataError(f"checksum: cannot read {name}.v1.yaml ({type(exc).__name__})") from exc
    return out


def write_checksums(data_dir: Path) -> None:
    manifest = {"version": 1, "ruleset": CHECKSUMS, "algorithm": "sha256", "files": compute_checksums(data_dir)}
    header = "# sha256 of each data file. Regenerate with loader.write_checksums(DATA_DIR) after a reviewed edit.\n"
    _path(data_dir, CHECKSUMS).write_text(header + yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")


def verify_checksums(data_dir: Path) -> None:
    try:
        raw = yaml.safe_load(_path(data_dir, CHECKSUMS).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PlansDataError(f"checksum manifest missing or unreadable ({type(exc).__name__})") from exc
    files = raw.get("files") if isinstance(raw, dict) else None
    if not isinstance(files, dict) or set(files) != set(FILES) or raw.get("algorithm") != "sha256":
        raise PlansDataError("checksum manifest must list exactly the data files with sha256")
    for name, actual in compute_checksums(data_dir).items():
        if files[name] != actual:
            raise PlansDataError(f"checksum mismatch for {name}.v1.yaml (the file changed since it was reviewed)")


def _read(data_dir: Path, name: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(_path(data_dir, name).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise PlansDataError(f"{name}: cannot read data file ({type(exc).__name__})") from exc
    if not isinstance(raw, dict):
        raise PlansDataError(f"{name}: needs a mapping at the top level")
    for key in ("version", "ruleset", "checked_on"):
        if raw.get(key) in (None, ""):
            raise PlansDataError(f"{name}: needs top-level version, ruleset and checked_on (missing {key})")
    if raw["version"] != 1 or raw["ruleset"] != name:
        raise PlansDataError(f"{name}: unexpected version or ruleset name")
    schema.parse_date(name, "header", "checked_on", raw["checked_on"])
    return raw


def _entries(raw: dict[str, Any], name: str, section: str) -> list[dict[str, Any]]:
    entries = raw.get(section)
    if not isinstance(entries, list) or not entries:
        raise PlansDataError(f"{name}: needs a non-empty '{section}' list")
    return entries


_NON_WORD = re.compile(r"[^\w]+")


def _norm(text: str) -> str:
    return " " + _NON_WORD.sub(" ", text.lower()).strip() + " "


def allergen_hits(text: str, allergens: Iterable[Allergen]) -> set[str]:
    """Keys of the allergens (and stated intolerances) whose terms appear in `text` (word match, simple plurals)."""
    haystack = _norm(text)
    hits = set()
    for allergen in allergens:
        for term in allergen.all_terms():
            needle = _norm(term).strip()
            if f" {needle} " in haystack or f" {needle}s " in haystack or f" {needle}es " in haystack:
                hits.add(allergen.key)
                break
    return hits


def _cross_checks(
    rules: tuple[GuidelineRule, ...],
    allergens: tuple[Allergen, ...],
    gates: tuple[Gate, ...],
    default_id: str,
    switches: dict[str, str],
) -> None:
    gate_ids = {g.id for g in gates}
    by_id = {g.id: g for g in gates}
    examples = {e.lower() for r in rules for e in r.examples}
    for rule in rules:
        unknown = set(rule.suppressed_by) - gate_ids
        if unknown:
            raise PlansDataError(f"guideline_rules: {rule.id} suppressed_by names unknown gate(s) {sorted(unknown)}")
        if rule.area == "nutrition":
            if not set(REQUIRED_OFF) <= set(rule.suppressed_by):
                raise PlansDataError(f"guideline_rules: {rule.id} must be suppressed by gate.ed and gate.minor")
            computed = sorted(allergen_hits(" ; ".join([rule.text, *rule.examples]), allergens))
            if sorted(rule.allergen_tags) != computed:
                declared = sorted(rule.allergen_tags)
                raise PlansDataError(
                    f"guideline_rules: {rule.id} allergen_tags {declared} do not match the map ({computed})"
                )
    for gate in gates:
        missing = {e.lower() for e in gate.effects.get("remove_examples", ())} - examples
        if missing:
            raise PlansDataError(
                f"condition_gates: {gate.id} remove_examples names examples no item has: {sorted(missing)}"
            )
    if default_id not in by_id or by_id[default_id].matches:
        raise PlansDataError("condition_gates: default_gate must exist and have empty matches")
    if (
        switches.get("ed_risk") != "gate.ed"
        or switches.get("minor") != "gate.minor"
        or set(switches) != {"ed_risk", "minor"}
    ):
        raise PlansDataError("condition_gates: switches must be exactly ed_risk -> gate.ed and minor -> gate.minor")
    if any(g not in by_id for g in switches.values()):
        raise PlansDataError("condition_gates: a switch names a gate that does not exist")
    if by_id["gate.minor"].actions != {"nutrition": "off", "activity": "off", "sleep": "off"}:
        raise PlansDataError("condition_gates: gate.minor must switch every area off")
    ed = by_id["gate.ed"].actions
    if ed["nutrition"] != "off" or ed["activity"] not in ("off", "progression_off"):
        raise PlansDataError("condition_gates: gate.ed must switch nutrition off and activity progression off")
    keys = {a.key for a in allergens if a.kind == "allergen"}
    if keys != {"milk", "eggs", "fish", "crustacean_shellfish", "tree_nuts", "peanuts", "wheat", "soybeans", "sesame"}:
        raise PlansDataError("allergen_map: must list exactly the nine US major allergens")


def load_ruleset(clock: Clock | None = None, *, data_dir: Path | None = None) -> Ruleset:
    """Validate and load everything. Stale items are flagged in `.stale`, not rejected (they stay visible)."""
    directory = data_dir or DATA_DIR
    today = (clock or SystemClock()).now_utc().date()
    verify_checksums(directory)
    raw_rules = _read(directory, "guideline_rules")
    raw_allergens = _read(directory, "allergen_map")
    raw_gates = _read(directory, "condition_gates")
    rules = tuple(schema.validate_guideline_rule(e) for e in _entries(raw_rules, "guideline_rules", "rules"))
    allergens = tuple(schema.validate_allergen(e) for e in _entries(raw_allergens, "allergen_map", "allergens"))
    gates = tuple(schema.validate_gate(e) for e in _entries(raw_gates, "condition_gates", "gates"))
    seen: set[str] = set()
    for item in (*rules, *allergens, *gates):
        if item.id in seen:
            raise PlansDataError(f"duplicate id {item.id}")
        seen.add(item.id)
        if item.checked_on > today + FUTURE_SLACK:
            raise PlansDataError(f"{item.id}: checked_on {item.checked_on.isoformat()} is in the future")
    switches = raw_gates.get("switches")
    default_id = raw_gates.get("default_gate")
    if not isinstance(switches, dict) or not isinstance(default_id, str):
        raise PlansDataError("condition_gates: needs default_gate and switches")
    _cross_checks(rules, allergens, gates, default_id, {str(k): str(v) for k, v in switches.items()})
    stale = tuple((i.id, i.review_due) for i in (*rules, *allergens, *gates) if staleness.is_stale(i.review_due, today))
    return Ruleset(rules, allergens, gates, default_id, {str(k): str(v) for k, v in switches.items()}, stale)


def load_for_planning(clock: Clock | None = None, *, data_dir: Path | None = None) -> Ruleset:
    """Like `load_ruleset`, but raises `StaleDataError` if any item is past its review: no plan from stale data."""
    ruleset = load_ruleset(clock, data_dir=data_dir)
    today = (clock or SystemClock()).now_utc().date()
    staleness.raise_if_stale(ruleset.stale, today)
    return ruleset


def load_unverified(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Documentation only: UNVERIFIED entries never become plan items."""
    raw = _read(data_dir or DATA_DIR, "unverified")
    return [schema.validate_unverified(e) for e in _entries(raw, "unverified", "entries")]


def render_guidelines_md(ruleset: Ruleset) -> str:
    """The text of docs/GUIDELINES.md: every item with its URL, quote and dates, then the UNVERIFIED list."""
    out = [
        "# Guideline items (generated)",
        "",
        "Generated from `src/vitalis/plans/data/*.v1.yaml` by `loader.render_guidelines_md`; a test fails "
        "if this file drifts from the data. Do not edit by hand. Quotes are the lines read on the checked date "
        "(WebFetch extracts, or pdftotext for the PAG PDF); see `src/vitalis/plans/data/SOURCES.md` for limits.",
        "",
        "General guidance from public health sources, not medical advice for you. "
        "Nothing here is clinician-reviewed yet.",
        "",
    ]

    def block(item: Any, heading: str, extra: list[str]) -> None:
        out.append(f"### `{item.id}`")
        out.append("")
        out.append(f"- Kind: {heading}; tier {item.tier}")
        out.append(f"- Text: {item.text}")
        out.extend(extra)
        out.append(f"- Source `{item.source_id}`: {item.source_url}")
        out.append(f'- Quote: "{item.quoted_line}"')
        for c in item.corroboration:
            out.append(f"- Also `{c.source_id}`: {c.source_url}")
            out.append(f'  - Quote: "{c.quoted_line}"')
        out.append(f"- Checked {item.checked_on.isoformat()}; review due {item.review_due.isoformat()}")
        out.append("")

    out += [f"## Guideline rules ({len(ruleset.rules)})", ""]
    for r in ruleset.rules:
        extra = []
        if r.area == "nutrition":
            note = " (one source badge, clinician sign-off before release)" if r.badge else ""
            extra.append(f"- Agreement: {r.agreement}{note}; list {r.list}")
        if r.audience:
            extra.append(f"- Audience: {r.audience}")
        block(r, r.area, extra)
    out += [f"## Allergen map ({len(ruleset.allergens)})", ""]
    for a in ruleset.allergens:
        block(
            a,
            a.kind,
            [
                f"- Source-backed terms: {', '.join(a.fda_named_terms) or 'none'}",
                f"- Matching vocabulary: project-curated, {len(a.all_terms())} terms (see the data file)",
            ],
        )
    out += [f"## Condition gates ({len(ruleset.gates)})", ""]
    for g in ruleset.gates:
        acts = ", ".join(f"{k} {v}" for k, v in g.actions.items())
        block(g, "gate", [f"- Card: `{g.card_id}`; actions: {acts}"])
    unverified = load_unverified()
    out += [f"## UNVERIFIED, never loaded ({len(unverified)})", ""]
    for u in unverified:
        out.append(f"- `{u['id']}` {u['source_url']}: {u['reason']} (tried {u['tried_on']})")
    out.append("")
    return "\n".join(out)
