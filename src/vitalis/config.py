"""Configuration: LLM settings from the environment, non-secret settings from config.toml.

The API key is never logged, printed or placed in exception text.
"""

from __future__ import annotations

import os
import re
import stat
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vitalis import paths

ENV_KEYS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(Exception):
    """A configuration problem. Messages never contain secret values."""


def redact(text: str, secrets: Iterable[str | None]) -> str:
    """Replace every secret occurrence in `text` with ***."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


@dataclass(frozen=True)
class LLMSettings:
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    model: str | None = None

    def __str__(self) -> str:
        key = "<set>" if self.api_key else "<unset>"
        return f"LLMSettings(base_url={self.base_url!r}, api_key={key}, model={self.model!r})"


def _parse_env_file(path: Path) -> dict[str, str]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}
    if stat.S_ISLNK(info.st_mode):
        raise ConfigError(f"{path} is a symlink; refusing to read it (use a regular file with mode 0600)")
    mode = stat.S_IMODE(info.st_mode)
    if mode != 0o600:
        raise ConfigError(f"{path} has mode {mode:04o}; it must be 0600 (run: chmod 600 {path})")
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ConfigError(f"{path}: line {number} is not KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def load_llm_settings(env: Mapping[str, str] | None = None, env_file: Path | None = None) -> LLMSettings:
    """Read LLM_* settings. The environment wins; the env file fills gaps and must be mode 0600."""
    environ = os.environ if env is None else env
    file_values = _parse_env_file(env_file if env_file is not None else paths.llm_env_file())

    def pick(name: str) -> str | None:
        return environ.get(name) or file_values.get(name) or None

    return LLMSettings(base_url=pick("LLM_BASE_URL"), api_key=pick("LLM_API_KEY"), model=pick("LLM_MODEL"))


REGIONS = ("US", "UK", "IE", "EU", "CA", "AU", "IN", "OTHER")


@dataclass(frozen=True)
class Settings:
    """Non-secret settings (config.toml)."""

    region: str = "US"
    quiet_start: str = "21:30"
    quiet_end: str = "08:00"


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"config.toml: [{name}] must be a table")
    return value


def _hhmm(table: dict[str, Any], key: str, default: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str) or not _HHMM.match(value):
        raise ConfigError(f"config.toml: reminders.{key} must look like HH:MM")
    return value


def _region(table: dict[str, Any], default: str) -> str:
    value = table.get("region", default)
    if not isinstance(value, str) or value not in REGIONS:
        raise ConfigError(f"config.toml: profile.region must be one of {', '.join(REGIONS)}")
    return value


def load_settings(path: Path | None = None) -> Settings:
    """Load config.toml (missing file means defaults)."""
    target = path if path is not None else paths.config_file()
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return Settings()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{target} is not valid TOML: {exc}") from exc
    profile, reminders = _section(data, "profile"), _section(data, "reminders")
    defaults = Settings()
    return Settings(
        region=_region(profile, defaults.region),
        quiet_start=_hhmm(reminders, "quiet_start", defaults.quiet_start),
        quiet_end=_hhmm(reminders, "quiet_end", defaults.quiet_end),
    )
