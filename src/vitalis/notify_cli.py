"""`vitalis notify install | uninstall | status`: the background helper as a systemd USER service.

Nothing here runs unless the person types the command. It never needs root, never touches system-wide files, prints
every step, and `--dry-run` prints the steps and the unit text without writing or running anything. The helper is the
existing reminder daemon (`python -m vitalis.daemon.loop`): it only reads and writes the local database and talks to the
desktop notification service; the unit denies the network.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from vitalis import paths
from vitalis.daemon import desktop

__all__ = ["UNIT_NAME", "build_parser", "main", "render_unit", "unit_dir"]

UNIT_NAME = "vitalis-daemon.service"
Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]

_UNIT = """\
# Vitalis background helper (reminders and the optional nudges). A systemd USER unit: no root, no system-wide install.
# Written by `vitalis notify install`; remove it with `vitalis notify uninstall`. Logs hold no health text:
#   journalctl --user -u vitalis-daemon -f

[Unit]
Description=Vitalis reminder daemon (local only: no network, no model)
After=dbus.socket
# A schema newer than this code exits with status 3 and must not restart in a loop.
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
ExecStart={exec_start}
Restart=on-failure
RestartSec=10
RestartPreventExitStatus=2 3
KillSignal=SIGTERM
TimeoutStopSec=15

# Gentle on the laptop: lowest priority, one thread, a small CPU share.
Nice=19
CPUWeight=20
CPUQuota=25%
TasksMax=16
Environment=OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
{extra_env}
# Least privilege.
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths={data_dir}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictNamespaces=yes
RestrictRealtime=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
RestrictAddressFamilies=AF_UNIX
IPAddressDeny=any
UMask=0077

[Install]
WantedBy=default.target
"""


def _quote(value: str) -> str:
    return shlex.quote(value) if any(ch in value for ch in " \t\"'\\$") else value


def unit_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base and os.path.isabs(base) else Path.home() / ".config"
    return root / "systemd" / "user"


def render_unit(python: str | None = None) -> str:
    """The unit text for this machine: this Python, this data directory, and any XDG overrides in effect now."""
    exe = python or sys.executable
    extra = [
        f'Environment="{name}={os.environ[name]}"'
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME")
        if os.environ.get(name) and os.path.isabs(os.environ[name]) and '"' not in os.environ[name]
    ]
    return _UNIT.format(
        exec_start=f"{_quote(exe)} -m vitalis.daemon.loop",
        data_dir=_quote(str(paths.data_dir())),
        extra_env="\n".join(extra) + ("\n" if extra else ""),
    )


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        list(argv), capture_output=True, text=True, timeout=30, check=False
    )


def _say(text: str) -> None:
    print(text)


def _systemctl(run: Runner, dry: bool, *args: str) -> int:
    argv = ["systemctl", "--user", *args]
    _say(f"  run: {' '.join(argv)}" + ("   (dry run: not executed)" if dry else ""))
    if dry:
        return 0
    try:
        done = run(argv)
    except (OSError, subprocess.SubprocessError) as exc:
        _say(f"  failed: {exc}")
        return 1
    if done.returncode != 0:
        _say(f"  failed (exit {done.returncode}): {done.stderr.strip()[:200]}")
    return done.returncode


def install(dry: bool, run: Runner = _run) -> int:
    target = unit_dir() / UNIT_NAME
    text = render_unit()
    _say(f"Install the Vitalis background helper ({'dry run' if dry else 'for real'}).")
    _say(f"  unit file: {target}")
    _say(f"  data directory (read-write for the helper): {paths.data_dir()}")
    if dry:
        _say("  unit text that would be written:")
        _say("".join("    " + line + "\n" for line in text.splitlines()).rstrip("\n"))
    else:
        paths.data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_text(encoding="utf-8") == text:
            _say("  unit file is already up to date; leaving it as it is")
        else:
            target.write_text(text, encoding="utf-8")
            target.chmod(0o644)
            _say("  wrote the unit file")
    for args in (("daemon-reload",), ("enable", "--now", UNIT_NAME)):
        if _systemctl(run, dry, *args) != 0:
            return 1
    _say("Done. Check it with: vitalis notify status")
    return 0


def uninstall(dry: bool, run: Runner = _run) -> int:
    target = unit_dir() / UNIT_NAME
    _say(f"Remove the Vitalis background helper ({'dry run' if dry else 'for real'}).")
    _say(f"  unit file: {target}")
    # A helper that was never installed is not an error: disable fails quietly, the file is simply absent.
    _systemctl(run, dry, "disable", "--now", UNIT_NAME)
    if dry:
        _say(f"  would delete {target} if it exists   (dry run: not executed)")
    elif target.exists():
        target.unlink()
        _say("  deleted the unit file")
    else:
        _say("  no unit file there; nothing to delete")
    if _systemctl(run, dry, "daemon-reload") != 0:
        return 1
    _say("Done. Your data and settings were not touched.")
    return 0


def status(dry: bool, run: Runner = _run) -> int:
    target = unit_dir() / UNIT_NAME
    _say(f"unit file: {target} ({'present' if target.exists() else 'not installed'})")
    for word in ("is-enabled", "is-active"):
        if dry:
            _say(f"  would run: systemctl --user {word} {UNIT_NAME}   (dry run: not executed)")
            continue
        try:
            done = run(["systemctl", "--user", word, UNIT_NAME])
            out = (done.stdout or done.stderr).strip() or f"exit {done.returncode}"
        except (OSError, subprocess.SubprocessError) as exc:
            out = f"unknown ({exc})"
        _say(f"  {word}: {out}")
    possible, reason = desktop.availability()
    _say(f"desktop notifications: {'possible' if possible else 'not available'} ({reason})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vitalis notify", description="Manage the background notification helper.")
    sub = parser.add_subparsers(dest="action", required=True)
    for name, text in (
        ("install", "write the systemd user unit and enable it"),
        ("uninstall", "disable the unit and delete it (your data is kept)"),
        ("status", "show whether it is installed, enabled and running"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--dry-run", action="store_true", help="print what would happen; change nothing")
    return parser


def main(argv: Sequence[str] | None = None, run: Runner = _run) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    actions = {"install": install, "uninstall": uninstall, "status": status}
    return actions[args.action](args.dry_run, run)
