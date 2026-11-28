"""The long-lived loop, the entry point, the schema guard, and the no-model, no-network guarantee."""

from __future__ import annotations

import ast
import signal
import socket
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from dhelpers import T0, Env, jsonl, make_env, one_off

import vitalis.daemon
from vitalis.config import Settings
from vitalis.daemon import loop
from vitalis.db import connection as dbc
from vitalis.db import migrate, repo


def make_daemon(env: Env, **kw: Any) -> loop.Daemon:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        env.clock.advance(seconds)

    daemon = loop.Daemon(
        env.path / "app.db",
        clock=env.clock,
        notifiers=[env.notifier],
        settings=env.settings,
        sleep=sleep,
        system_zone=lambda: "UTC",
        dnd_probe=lambda: False,
        **kw,
    )
    daemon.slept = slept  # type: ignore[attr-defined]
    return daemon


def test_loop_ticks_every_30_seconds_with_the_injected_clock_and_sleep(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    one_off(env, T0 + timedelta(seconds=70))
    daemon = make_daemon(env)
    assert daemon.run(max_ticks=4) == 0
    assert daemon.slept == [30.0, 30.0, 30.0]
    assert len(env.lines()) == 1


def test_loop_stops_gracefully_on_request(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    daemon = make_daemon(env)
    daemon.request_stop()
    assert daemon.run(max_ticks=50) == 0
    assert daemon.ticks == 0


def test_a_failing_tick_is_logged_and_the_loop_continues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = make_env(tmp_path)
    calls = {"n": 0}
    real = loop.tick

    def flaky(*a: Any, **k: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(*a, **k)

    monkeypatch.setattr(loop, "tick", flaky)
    daemon = make_daemon(env)
    daemon.run(max_ticks=3)
    assert daemon.failed_ticks == 1 and daemon.ticks == 3


def test_refuses_a_database_from_newer_code(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.db.execute(f"PRAGMA user_version={migrate.latest_version() + 5}")
    env.db.close()
    daemon = loop.Daemon(tmp_path / "app.db", notifiers=[], settings=Settings())
    with pytest.raises(migrate.SchemaTooNewError):
        daemon.run(max_ticks=1)


def test_main_with_capture_runs_and_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    migrate.migrate(conn, backups_dir=tmp_path / "bk", now=T0)
    repo.set_setting(conn, "current_tz", "UTC", 1)
    conn.close()
    code = loop.main(["--db", str(tmp_path / "app.db"), "--capture", str(tmp_path / "c.jsonl"), "--max-ticks", "1"])
    assert code == 0 and jsonl(tmp_path / "c.jsonl") == []


def test_main_exits_3_on_a_newer_schema(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    conn = dbc.connect(tmp_path / "app.db")
    conn.execute("PRAGMA user_version=999")
    conn.close()
    assert loop.main(["--db", str(tmp_path / "app.db"), "--max-ticks", "1", "--capture", str(tmp_path / "c")]) == 3
    assert "refusing to start" in capsys.readouterr().err


def test_signal_handlers_request_a_stop_and_are_restored(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    daemon = make_daemon(env)
    previous = loop.install_signal_handlers(daemon)
    try:
        signal.raise_signal(signal.SIGTERM)
        assert daemon.stopping
    finally:
        loop.restore_signal_handlers(previous)
    assert signal.getsignal(signal.SIGTERM) is previous[signal.SIGTERM]


def test_default_sleep_is_an_event_wait_so_suspend_resumes_within_a_tick(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    daemon = loop.Daemon(env.path / "app.db", clock=env.clock, notifiers=[], settings=env.settings)
    assert daemon._sleep == daemon._stop.wait


def _daemon_sources() -> list[Path]:
    root = Path(vitalis.daemon.__file__).parent
    return sorted(root.glob("*.py"))


def test_daemon_code_never_imports_a_model_client_or_a_network_library() -> None:
    forbidden = (
        "vitalis.llm",
        "httpx",
        "requests",
        "urllib.request",
        "http.client",
        "aiohttp",
        "openai",
        "vitalis.search",
        "verified_search",
    )
    for path in _daemon_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            for name in names:
                assert not name.startswith(forbidden), f"{path.name} imports {name}"


def test_a_full_tick_opens_no_network_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[Any] = []
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: attempts.append(addr))
    env = make_env(tmp_path)
    env.setting("nudge_log_today", True)
    one_off(env, T0 - timedelta(seconds=5))
    env.tick()
    assert attempts == []


def test_no_second_thread_is_started_by_a_tick(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    before = threading.active_count()
    env.tick()
    assert threading.active_count() == before
