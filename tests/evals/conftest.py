"""Make `evals` (project root) and the shared `plan_reword` test helpers importable however pytest is started."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, ROOT / "tests", ROOT / "tests" / "llm"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
