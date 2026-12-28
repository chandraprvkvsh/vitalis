"""The value object written to `safety_events` (no health text: a keyed hash only).

The hash is HMAC-SHA256 of the normalised text under a local random secret (`safety_events.key` in the data
directory, mode 0600, created on first use). An unkeyed hash of a short phrase such as "kms" can be recovered by a
dictionary; the keyed one cannot be checked without the secret. The secret never leaves this machine.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from vitalis import paths
from vitalis.safety.normalize import normalize

Stage = Literal["pre", "post"]
KEY_BYTES = 32
_EPHEMERAL: dict[str, bytes] = {}


@dataclass(frozen=True)
class SafetyEvent:
    detector: str
    rule_id: str
    ruleset_version: str
    stage: Stage
    variant: str | None
    action: str
    excerpt_hash: str


def secret_path() -> Path:
    return paths.data_dir() / "safety_events.key"


def _read_key(path: Path) -> bytes | None:
    try:
        key = path.read_bytes()
    except OSError:
        return None
    if len(key) < KEY_BYTES:
        return None
    try:
        if stat.S_IMODE(os.stat(path).st_mode) != 0o600:
            os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def _secret() -> bytes:
    """The local secret. Created on first use; if the data directory cannot be written, a per-process key is used
    so the gate still never raises (hashes then do not match across restarts)."""
    path = secret_path()
    key = _read_key(path)
    if key is not None:
        return key
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fresh = secrets.token_bytes(KEY_BYTES)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return _read_key(path) or _EPHEMERAL.setdefault(str(path), fresh)
        with os.fdopen(fd, "wb") as handle:
            handle.write(fresh)
        return fresh
    except OSError:
        return _EPHEMERAL.setdefault(str(path), secrets.token_bytes(KEY_BYTES))


def hash_normalized(norm: str) -> str:
    """HMAC-SHA256 (hex) of already-normalised text."""
    return hmac.new(_secret(), norm.encode("utf-8"), hashlib.sha256).hexdigest()


def excerpt_hash(text: str) -> str:
    """Keyed hash of the normalised text. The text itself is never stored."""
    return hash_normalized(normalize(text))


def make_event(
    detector: str,
    rule_id: str,
    version: int,
    stage: Stage,
    variant: str | None,
    action: str,
    text: str,
    *,
    digest: str | None = None,
) -> SafetyEvent:
    """`digest` is a precomputed `excerpt_hash`/`hash_normalized` value; pass it to hash a long text once."""
    return SafetyEvent(detector, rule_id, f"v{version}", stage, variant, action, digest or excerpt_hash(text))
