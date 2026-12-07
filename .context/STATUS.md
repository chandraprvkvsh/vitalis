# Current checkpoint

- Updated: 2026-12-07T14:12:35Z
- Task/branch: built-in source-grounded search and thinking-model probe / feat/local-verified-research.
- Inspected base HEAD: a78e23adb7a4409535d56c6fba51bcd02f8b594e.
- Goal: make optional research usable without a missing sibling package, keeping confirmation, minimisation, source allowlists, safety gates and fail-closed answers.
- Implemented: search/native.py, web factory/status and search_smoke support explicit loopback SearxNG; public HTTPS sources use validated pinned IPs/SNI, manual checked redirects, no credentials/proxies, bounded sequential reads and exact extractive passages (two per page, ranked by overlap). Legacy adapter retained. No claim of clinical truth verification. tasks.py counts unique page URLs, not passages. Baseline doctor probes suppress reasoning with compatibility fallback.
- Verification: full offline suite 8,597 passed, 5 deselected, 152 xfailed, 64 xpassed (669.21s). Known safety-corpus misses remain; this is not complete medical-safety coverage. Subsequent relevance/source-count changes: failing regressions reproduced; 489 search/web/service tests and final 117 task/search/native tests passed. Changed-source Ruff and mypy (5 modules) passed. Live source fetch verified hostname TLS via pinned IP. Final live search-to-LAN-model answer cited a fetched tier-1 NIH page and counted one source correctly, in a disposable database.
- Runtime: opt-in search enabled in private local service settings. Private model settings and user data are excluded from publication.
- State: source reviewed and tested; user requested a PR. Context/startup files are new, still require staging/commit. No commit/push yet.
- Next: staged diff/credential scan, commit and open PR; do not merge. Optional reminder daemon and real microphone checks remain outside this change.
