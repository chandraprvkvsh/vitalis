"""Command line entry point: `vitalis`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from vitalis import __version__
from vitalis.doctor import run_doctor

DEFAULT_PORT = 8765

_STUBS = {
    "init": "create config and data directories",
    "setup-voice": "download and verify the speech-to-text model",
    "daemon": "run the reminder daemon",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vitalis", description="Vitalis: a local-first assistant.")
    parser.add_argument("--version", action="version", version=f"vitalis {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    doctor = sub.add_parser("doctor", help="check the environment and optionally probe the LLM endpoint")
    doctor.add_argument("--llm", action="store_true", help="probe the LLM endpoint (a handful of tiny requests)")
    doctor.add_argument("--base-url", default=None, help="endpoint to probe (default: LLM_BASE_URL)")
    doctor.add_argument("--gap", type=float, default=1.0, help="seconds between probe requests (default: 1)")
    serve = sub.add_parser("serve", help="start the local web UI (127.0.0.1 only)")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port to listen on (default: {DEFAULT_PORT})")
    notify = sub.add_parser("notify", help="install, remove or check the background notification helper")
    notify.add_argument("rest", nargs=argparse.REMAINDER, help="install | uninstall | status [--dry-run]")
    transcribe = sub.add_parser("transcribe", help="turn a short audio file into text here (nothing is kept)")
    transcribe.add_argument("file", help="a wav, webm, ogg or mp4 recording, at most 5 MB and 120 seconds")
    export = sub.add_parser("export", help="write your logged timeline to a file (read-only)")
    export.add_argument("what", choices=["timeline"], help="what to export")
    export.add_argument("--format", choices=["csv", "md"], default="csv", help="csv (default) or md")
    export.add_argument("--out", default=None, help="file to write (mode 0600); default: print to the terminal")
    export.add_argument("--overwrite", action="store_true", help="replace --out if it already exists")
    for name, text in _STUBS.items():
        sub.add_parser(name, help=f"{text} (not implemented yet)")
    return parser


def _export(fmt: str, out: str | None, overwrite: bool) -> int:
    """Timeline export from the existing database. It never creates a database and never writes to it."""
    from vitalis import paths
    from vitalis.db import connection
    from vitalis.services import timeline

    if not paths.db_path().is_file():
        print("vitalis export: no database found; nothing to export", file=sys.stderr)
        return 1
    conn = connection.connect(paths.db_path())
    try:
        if out is None:
            sys.stdout.write(timeline.render(conn, fmt))
        else:
            print(f"wrote {timeline.export_timeline(conn, out, fmt, overwrite=overwrite)}")
    except timeline.TimelineExportError as exc:
        print(f"vitalis export: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "doctor":
        return run_doctor(llm=args.llm, base_url=args.base_url, gap_s=args.gap)
    if args.command == "serve":
        from vitalis.web.server import serve

        return serve(args.port)
    if args.command == "notify":
        from vitalis.notify_cli import main as notify_main

        return notify_main(args.rest)
    if args.command == "transcribe":
        from vitalis.voice.cli import transcribe_file

        return transcribe_file(args.file)
    if args.command == "export":
        return _export(args.format, args.out, args.overwrite)
    print(f"vitalis {args.command}: not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
