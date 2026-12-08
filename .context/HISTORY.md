# Work history

## 2026-12-08T01:31:47Z — native two-OS regression checks added
- Branch/base: feat/local-verified-research / f0dca1b8c612a385d70f13ecc7dc28d769fc9b81. Changed .github/workflows/portability.yml and docs/SEARCH.md; production model/research behavior unchanged.
- Verification: Linux focused config/doctor/web-security 52 passed; YAML parsed/read-only permissions checked. Native Mac and final Linux/Qwen checks pending.
- Next: push existing PR update and collect native CI; no merge.

## 2026-12-07T14:25:58Z — requested PR opened
- Branch/base: feat/local-verified-research / 12d26adc716dce8c0470685e082282494b3f1647. Tested source commit pushed; PR https://github.com/chandraprvkvsh/vitalis/pull/1 is open.
- Changed: checkpoint publication metadata only; source/test results unchanged. No tests repeated for documentation-only handoff. Private configuration excluded; no automatic merge.
- Next: Review the open PR; do not automatically merge. Detailed validation and limitations remain above and in the verification notes. Command: gh pr view 1 --repo chandraprvkvsh/vitalis.

## 2026-12-07T14:12:35Z — built-in research verified
- Branch/base: feat/local-verified-research / a78e23adb7a4409535d56c6fba51bcd02f8b594e.
- Changed: src/vitalis/search/native.py, search/web integration, scripts/search_smoke.py, docs/SEARCH.md, pyproject.toml, tasks.py source counts, doctor.py and regression tests; checkpoints/startup pointers.
- Why: optional sibling research package was unavailable; explicitly configured local SearxNG now supplies fetched allowlisted passages to the existing local-model/safety pipeline. No snippets or model paraphrases are labelled source evidence.
- Verification: full offline 8,597 passed, 5 deselected, 152 xfailed, 64 xpassed; subsequent ranking/counting regressions reproduced and fixed (489 search/web/service and 117 final task/search/native passed), Ruff/mypy passed. Final public-query live flow answered from a fetched NIH page using the configured LAN model, disposable DB only. Known safety-corpus failures remain expected/unresolved.
- Next: stage reviewed source, scan for credentials and open the requested PR. No private env/service files included; no automatic merge.

## 2026-12-07T03:02:18Z — local model integration and focused verification
- Branch/base: main / a78e23adb7a4409535d56c6fba51bcd02f8b594e. Changed: src/vitalis/doctor.py, tests/unit/test_doctor.py; checkpoint/startup guidance maintained.
- Why: connect through the explicit LAN model without relaxing app URL safety checks or changing private data.
- Verification: 52 focused config/doctor/web-security tests passed; changed-source Ruff and mypy passed; live doctor chat and JSON schema passed; UI/doctor HTTP 200, plan guideline data current.
- Handoff: Full offline suite pending approval. Optional verified-search backend is missing; local/GitHub sibling lookup found no accessible source. Search remains off with privacy/medical gates preserved. Reminder daemon is not enabled. No staging/commit/push. Checkpoint files remain untracked until a later authorized commit.

## 2026-12-07T02:02:10Z — initialized local functionality checkpoint
- Branch/base: main / a78e23adb7a4409535d56c6fba51bcd02f8b594e. Repository was clean at task start.
- Changed: .context/STATUS.md, .context/HISTORY.md, AGENTS.md, CLAUDE.md; added durable checkpoints as required by the working agreement.
- Verification: Git status/diffs/recent commits and package metadata inspected. No application tests run yet.
- Next: inspect configuration and service state; verify local app behavior with the LAN model. No stage/commit/push authorization.
