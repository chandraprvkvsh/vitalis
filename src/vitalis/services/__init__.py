"""Services layer (H7): capture, proposals and the confirm gate, profile, quick logs, plans, ask, summaries, export.

Adapted from Momentum's services (pattern only; see REUSE.md). The rule for every module here: a model or the
planner only ever creates `proposals` rows; a real record is written by a user action (a direct entry, or accepting
a proposal inside one `BEGIN IMMEDIATE` transaction that decides the proposal first and audits the write).
"""

from __future__ import annotations

__all__ = ["ask", "capture", "export", "logs", "plans", "profile", "proposals", "summaries"]
