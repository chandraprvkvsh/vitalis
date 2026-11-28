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
    transcribe = sub.add_parser("transcribe", help="turn a short audio file into text here (nothing is kept)")
    transcribe.add_argument("file", help="a wav, webm, ogg or mp4 recording, at most 5 MB and 120 seconds")
    for name, text in _STUBS.items():
        sub.add_parser(name, help=f"{text} (not implemented yet)")
    return parser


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
    if args.command == "transcribe":
        from vitalis.voice.cli import transcribe_file

        return transcribe_file(args.file)
    print(f"vitalis {args.command}: not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
