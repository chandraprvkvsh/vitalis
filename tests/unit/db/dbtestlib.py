"""Shared constants for the storage tests."""

from __future__ import annotations

from datetime import UTC, datetime

NOW_DT = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)
NOW = int(NOW_DT.timestamp())
