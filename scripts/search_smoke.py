#!/usr/bin/env python3
"""Run the configured REAL search backend. Not run by the tests, never in CI.

It uses the network (search providers, pages, and the LLM that verified-search is configured with), so it refuses
to run unless you pass `--i-understand-this-uses-the-network`. It shows the exact query first and asks before
sending anything. It does NOT call the Vitalis model: it stops after the adapter and prints the claims that
`answer_with_sources` would receive, plus what was dropped and why. Use `--with-llm` to also run the full
`ask_with_search` against the LLM from the environment (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY).

    scripts/search_smoke.py --i-understand-this-uses-the-network "does vitamin D reduce hip fractures?"

Set VITALIS_SEARXNG_URL to a loopback SearxNG root, or install the optional verified-search package.
Check the CPU load first; this script is not CPU heavy but
the verified-search client talks to a local LLM.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vitalis.search import copy as search_copy  # noqa: E402
from vitalis.search.adapter import (  # noqa: E402
    Researcher,
    ResearchUnavailable,
    VerifiedSearchResearcher,
    adapt,
    verified_search_available,
)
from vitalis.search.minimise import minimise  # noqa: E402
from vitalis.search.native import build_researcher  # noqa: E402

FLAG = "--i-understand-this-uses-the-network"


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="?", default="does vitamin D reduce hip fractures?")
    parser.add_argument(FLAG, dest="network_ok", action="store_true", help="required: acknowledges network use")
    parser.add_argument("--yes", action="store_true", help="skip the send/cancel prompt (the query is still printed)")
    parser.add_argument("--with-llm", action="store_true", help="also run ask_with_search with the environment LLM")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    if not args.network_ok:
        print(f"Refusing to run: this uses the network. Pass {FLAG} to confirm.", file=sys.stderr)
        return 2
    researcher: Researcher | None = build_researcher()
    if researcher is None and verified_search_available():
        researcher = VerifiedSearchResearcher()
    if researcher is None:
        print(
            "verified-search is not installed and local SearxNG is not configured (see docs/SEARCH.md).",
            file=sys.stderr,
        )
        return 3
    mini = minimise(args.question)
    if mini.blocked or not mini.query:
        print(f"Blocked before any search ({mini.reason}). Nothing was sent.", file=sys.stderr)
        return 4
    print(f"{search_copy.SEARCH_PREFIX}{mini.query}")
    if mini.sensitive_terms:
        print(f"(withheld from the query: {len(mini.sensitive_terms)} medication or diagnosis term(s))")
    if not args.yes and input("Send? [y/N] ").strip().lower() != "y":
        print("Cancelled. Nothing was sent.")
        return 0
    if args.with_llm:
        return run_full(args.question, researcher)
    try:
        report = researcher.research(mini.query, health=True)
    except ResearchUnavailable as exc:
        print(f"{search_copy.NO_RELIABLE_SOURCE} (search unavailable: {exc})")
        return 1
    today = datetime.now(UTC).date().isoformat()
    adapted = adapt(report, today=today)
    print(f"status={report.status} claims_from_search={len(report.claims)} usable={len(adapted.claims)} "
          f"dropped={dict(adapted.dropped)}")  # fmt: skip
    for claim in adapted.claims:
        print(f"[{claim.id}] tier {claim.tier} {claim.source_url}\n    {claim.quote[:200]}")
    if not adapted.claims:
        print(search_copy.NO_RELIABLE_SOURCE)
    return 0


def run_full(question: str, researcher: Researcher) -> int:
    from vitalis.config import load_llm_settings
    from vitalis.db import open_database
    from vitalis.llm.client import LLMClient
    from vitalis.llm.tasks import Tasks
    from vitalis.search.answer import ask_with_search, render_text

    llm = LLMClient.from_settings(load_llm_settings())
    with tempfile.TemporaryDirectory() as tmp:
        conn = open_database(Path(tmp) / "smoke.db")
        try:
            answer = ask_with_search(
                conn, question, tasks=Tasks(llm), researcher=researcher, confirm_query=lambda _p: "send",
                now_utc=int(datetime.now(UTC).timestamp()),
            )  # fmt: skip
            print(render_text(answer))
        finally:
            conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
