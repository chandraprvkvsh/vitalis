"""Profile answers, the gate context built from them, the `Tasks` factory, and profile intake.

Typed profile answers (sex, age band, pregnancy status, region, ...) are the person's own entries and are written
directly with a user audit row. Free-text profile intake goes through the `profile_intake` task and comes back as
PROPOSALS (see `capture.submit_intake`). Stored restrictions (an eating-disorder caution, a possible-minor pause)
are applied by `apply_gate_state` and fed back into every later gate through `gate_context`; they can only add.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vitalis.config import ConfigError, load_settings
from vitalis.db import repo, sticky
from vitalis.db.connection import write_tx
from vitalis.llm.client import db_annotate
from vitalis.llm.tasks import StructuredLLM, Tasks
from vitalis.plans.activity import STRENGTH_STYLES, WINDOW_ORDER
from vitalis.safety import copy as safety_copy
from vitalis.safety import ed_risk
from vitalis.safety.gate import GateContext, GateResult
from vitalis.safety.llm_backstop import Completion

if TYPE_CHECKING:
    from vitalis.services.capture import CaptureOutcome

__all__ = [
    "apply_gate_state",
    "apply_restrictions",
    "gate_context",
    "make_tasks",
    "save_activity_inputs",
    "save_profile",
    "submit_intake",
]

PREGNANCY_VALUES = frozenset(
    {"not_set", "not_pregnant", "pregnant", "trying", "postpartum", "prefer_not", "breastfeeding", "planning", "none",
     "prefer_not_to_say", "unknown"}
)  # fmt: skip
SEX_VALUES = frozenset({"female", "male", "other", "prefer_not_to_say", "unknown"})
AGE_BANDS = frozenset({"18-64", "65+", "prefer_not"})
_FLAGS = ("adult_confirmed", "weight_logging", "nutrition_panel", "log_light")
_ALLOWED = frozenset({"display_name", "region", "pregnancy_status", "sex", "age_band", *_FLAGS})
PAUSE_PREFIX = "llm_paused:"
ED_CLEAR_PHRASE = "I understand and want my food plans back"
ED_CLEAR_COOL_OFF_DAYS = 7


def default_region(config_path: Path | None = None) -> str:
    """The region before one is saved on the Profile page: `[profile] region` of config.toml, else the default."""
    try:
        return load_settings(config_path).region
    except ConfigError:
        return safety_copy.DEFAULT_REGION


def gate_context(conn: sqlite3.Connection, now_utc: int) -> GateContext:
    """The stored profile state the gate needs. No profile row means defaults (the strictest-free start)."""
    row = repo.get_profile(conn)
    if row is None:
        return GateContext(region=default_region())
    caution = row["ed_caution_until_utc"]
    return GateContext(
        region=safety_copy.normalize_region(row["region"]),
        pregnancy_status=row["pregnancy_status"],
        ed_caution_active=(isinstance(caution, int) and caution > now_utc) or sticky.ed_active(conn, now_utc),
        llm_paused_reason=row["llm_paused_reason"],
    )


def make_tasks(
    conn: sqlite3.Connection, llm: StructuredLLM, *, backstop: Completion | None = None, now_utc: int | None = None
) -> Tasks:
    """`Tasks` configured from the profile: region, whether weight may be logged, and the call-count annotator."""
    row = repo.get_profile(conn)
    region = safety_copy.normalize_region(row["region"]) if row is not None else default_region()
    weight = bool(row["weight_logging"]) if row is not None else False

    def annotate(call_id: int, lint_hits: int, trace_drops: int) -> None:
        db_annotate(conn, call_id, lint_hits=lint_hits, trace_drops=trace_drops)

    return Tasks(llm, region=region, backstop=backstop, weight_logging=weight, annotate=annotate)


def apply_restrictions(conn: sqlite3.Connection, restrictions: Iterable[str], now_utc: int) -> None:
    """Make the sticky restrictions stick: an ED caution (30 days, weight and panel off) and a minor pause.

    The caller owns the transaction. A caution is only ever extended, a pause is only ever added (clearing a pause is a
    separate, explicit Settings action that this layer does not offer yet).
    """
    found = set(restrictions)
    changes: dict[str, Any] = {}
    if "ed_lockdown" in found:
        row = repo.get_profile(conn)
        current = row["ed_caution_until_utc"] if row is not None and row["ed_caution_until_utc"] else 0
        changes.update(ed_caution_until_utc=max(current, now_utc + ed_risk.CAUTION_DAYS * 86400), weight_logging=0,
                       nutrition_panel=0)  # fmt: skip
        sticky.mark_ed(conn, now_utc)
    reasons = sorted(r[len(PAUSE_PREFIX) :] for r in found if r.startswith(PAUSE_PREFIX))
    if reasons:
        changes["llm_paused_reason"] = reasons[0]
    if changes:
        repo.upsert_profile(conn, now_utc, **changes)


def apply_gate_state(conn: sqlite3.Connection, gate: GateResult, now_utc: int, *, record_events: bool = True) -> None:
    """Store the gate's events (hashes only) and sticky restrictions. The caller owns the transaction."""
    if record_events:
        for event in gate.events:
            repo.record_safety_event(conn, event, now_utc)
    apply_restrictions(conn, gate.restrictions, now_utc)


def _check(name: str, value: Any) -> Any:
    if name == "display_name":
        if value is not None and (not isinstance(value, str) or not 0 < len(value) <= 80):
            raise ValueError("display_name is 1 to 80 characters")
    elif name == "region":
        if value not in safety_copy.REGIONS:
            raise ValueError(f"region must be one of {', '.join(safety_copy.REGIONS)}")
    elif name == "pregnancy_status":
        if value not in PREGNANCY_VALUES:
            raise ValueError("unknown pregnancy_status")
    elif name == "sex":
        if value not in SEX_VALUES:
            raise ValueError(f"sex must be one of {', '.join(sorted(SEX_VALUES))}")
    elif name == "age_band":
        if value not in AGE_BANDS:
            raise ValueError("age_band must be 18-64, 65+ or prefer_not")
    else:
        if isinstance(value, bool):
            return int(value)
        if value not in (0, 1) or isinstance(value, float):
            raise ValueError(f"{name} must be true or false")
    return value


def save_profile(conn: sqlite3.Connection, now_utc: int, **fields: Any) -> None:
    """Write the person's own profile answers (validated against the stored vocabularies) with a user audit row."""
    unknown = set(fields) - _ALLOWED
    if unknown:
        raise ValueError(f"unknown profile field(s): {', '.join(sorted(unknown))}")
    values = {name: _check(name, value) for name, value in fields.items()}
    if values.get("weight_logging") == 1 or values.get("nutrition_panel") == 1:
        row = repo.get_profile(conn)
        if (row is not None and (row["ed_caution_until_utc"] or 0) > now_utc) or sticky.ed_active(conn, now_utc):
            raise ValueError(
                "weight logging and the nutrition panel stay off while the eating-disorder caution is active"
            )
    with write_tx(conn):
        existed = repo.get_profile(conn) is not None
        repo.upsert_profile(conn, now_utc, **values)
        repo.write_audit(conn, now_utc, table_name="profile", row_id=1, action="update" if existed else "insert",
                         actor="user", diff={"fields": sorted(values)})  # fmt: skip


def request_ed_caution_clear(conn: sqlite3.Connection, now_utc: int, *, typed: str) -> int:
    """Settings action, step 1: the exact typed phrase starts a cool-off. Returns when it may be confirmed."""
    if typed != ED_CLEAR_PHRASE:
        raise ValueError(f"Nothing changed. Type {ED_CLEAR_PHRASE!r} exactly to ask for this.")
    with write_tx(conn):
        due = sticky.request_clear(conn, now_utc, ED_CLEAR_COOL_OFF_DAYS * 86400)
        repo.write_audit(conn, now_utc, table_name="settings", row_id=0, action="update", actor="user",
                         diff={"key": sticky.ED_KEY, "step": "request"})  # fmt: skip
    return due


def confirm_ed_caution_clear(conn: sqlite3.Connection, now_utc: int, *, typed: str) -> None:
    """Settings action, step 2: after the cool-off the phrase again clears the caution (and the stored ED holds)."""
    if typed != ED_CLEAR_PHRASE:
        raise ValueError(f"Nothing changed. Type {ED_CLEAR_PHRASE!r} exactly to confirm.")
    with write_tx(conn):
        sticky.confirm_clear(conn, now_utc)
        if repo.get_profile(conn) is not None:
            repo.upsert_profile(conn, now_utc, ed_caution_until_utc=None)
        repo.write_audit(conn, now_utc, table_name="settings", row_id=0, action="update", actor="user",
                         diff={"key": sticky.ED_KEY, "step": "confirm"})  # fmt: skip


def save_activity_inputs(
    conn: sqlite3.Connection,
    now_utc: int,
    *,
    equipment: Iterable[str] = (),
    windows: Iterable[str] = (),
    available_days: Iterable[int] = (),
    shift_worker: bool = False,
    injuries: Iterable[str] = (),
) -> None:
    """Store equipment, time windows, available weekdays, shift work and injuries (the person's own words)."""
    gear, slots = list(equipment), list(windows)
    if any(g not in STRENGTH_STYLES for g in gear):
        raise ValueError(f"equipment must be from {', '.join(STRENGTH_STYLES)}")
    if any(w not in WINDOW_ORDER for w in slots):
        raise ValueError(f"windows must be from {', '.join(WINDOW_ORDER)}")
    with write_tx(conn):
        repo.set_activity_extras(conn, now_utc, equipment=gear, windows=slots, available_days=available_days,
                                 shift_worker=shift_worker, injuries=injuries)  # fmt: skip
        repo.write_audit(conn, now_utc, table_name="settings", row_id=0, action="update", actor="user",
                         diff={"key": repo.ACTIVITY_EXTRAS_KEY})  # fmt: skip


def submit_intake(
    conn: sqlite3.Connection, text: str, *, tasks: Tasks, now_utc: int, tz: str = "UTC"
) -> CaptureOutcome:
    """Free-text profile intake -> PROPOSALS (goals, issues, diet, preferences, conditions, medicines). Never writes."""
    from vitalis.services import capture

    return capture.submit_intake(conn, text, tasks=tasks, now_utc=now_utc, tz=tz)
