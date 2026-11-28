"""Do Not Disturb probe: gsettings output is parsed; anything odd is unknown (None)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from vitalis.daemon import dnd


def runner(code: int, out: str) -> Any:
    return lambda argv: SimpleNamespace(returncode=code, stdout=out)


def test_banners_on_means_dnd_off() -> None:
    assert dnd.dnd_active(runner(0, "true\n")) is False


def test_banners_off_means_dnd_on() -> None:
    assert dnd.dnd_active(runner(0, "false\n")) is True


@pytest.mark.parametrize("out", ["", "maybe", "'true'"])
def test_unexpected_output_is_unknown(out: str) -> None:
    assert dnd.dnd_active(runner(0, out)) is None


def test_nonzero_exit_and_missing_binary_are_unknown() -> None:
    assert dnd.dnd_active(runner(1, "true")) is None

    def boom(argv: list[str]) -> Any:
        raise FileNotFoundError

    assert dnd.dnd_active(boom) is None

    def slow(argv: list[str]) -> Any:
        raise subprocess.TimeoutExpired("gsettings", 3)

    assert dnd.dnd_active(slow) is None
