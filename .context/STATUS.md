# Current checkpoint

- Updated: 2026-12-07T14:25:58Z
- Task/branch: built-in source-grounded search and thinking-model probe / feat/local-verified-research.
- Inspected base HEAD: 12d26adc716dce8c0470685e082282494b3f1647 (tested source commit inspected for this publication checkpoint).
- Goal: make optional research usable without a missing sibling package, keeping confirmation, minimisation, source allowlists, safety gates and fail-closed answers.
- Implemented: search/native.py, web factory/status and search_smoke support explicit loopback SearxNG; public HTTPS sources use validated pinned IPs/SNI, manual checked redirects, no credentials/proxies, bounded sequential reads and exact extractive passages (two per page, ranked by overlap). Legacy adapter retained. No claim of clinical truth verification. tasks.py counts unique page URLs, not passages. Baseline doctor probes suppress reasoning with compatibility fallback.
- Verification: full offline suite 8,597 passed, 5 deselected, 152 xfailed, 64 xpassed (669.21s). Known safety-corpus misses remain; this is not complete medical-safety coverage. Subsequent relevance/source-count changes: failing regressions reproduced; 489 search/web/service tests and final 117 task/search/native tests passed. Changed-source Ruff and mypy (5 modules) passed. Live source fetch verified hostname TLS via pinned IP. Final live search-to-LAN-model answer cited a fetched tier-1 NIH page and counted one source correctly, in a disposable database.
- Runtime: opt-in search enabled in private local service settings. Private model settings and user data are excluded from publication.
- Publication: tested source commit 12d26adc716dce8c0470685e082282494b3f1647 pushed on feat/local-verified-research; PR open: https://github.com/chandraprvkvsh/vitalis/pull/1.
- Next: Review the open PR; do not automatically merge. Detailed validation and limitations remain above and in the verification notes. Command: gh pr view 1 --repo chandraprvkvsh/vitalis.

- Final handoff: requested source PR is open; no automatic merge. Checkpoint publication is recorded by the following documentation commit. Private runtime/configuration remains outside Git.

- Portability task resumed 2026-12-08T01:10:13Z; branch feat/local-verified-research, inspected base f0dca1b8c612a385d70f13ecc7dc28d769fc9b81. User requests Linux and macOS compatibility and updated PRs. Preserve previous fixes and unrelated edits. Audit: Linux-only systemd app helper, bwrap-only coding smoke, mandatory thermal-run instructions, globally capped Next build workers and missing automatic Mac checks. Plan: OS-specific service adapters, isolated Docker Desktop coding check, platform-aware guidance/build limits, and native Mac CI for affected paths. Add focused regressions before fixes; no new full local suite requested/run. Next implement and test root platform adapters, then update app CI/docs and PRs.

- Portability checkpoint 2026-12-08T01:31:47Z: production model/research behavior is OS-independent and unchanged. Added native Linux/macOS offline CI and common foreground setup docs. Focused Linux config/doctor/web-security 52 passed. Workflow YAML parsed with read-only token. Native Mac CI and requested final full Linux/Qwen runs pending. Next push reviewed CI/docs and collect results.
