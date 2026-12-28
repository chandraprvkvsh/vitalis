# REUSE: files copied from Momentum


Copied once, read-only source: the sibling project `Momentum`, 2026-11-27. Ownership rule: whichever project implements a shared module first owns it.

| Local file | Source file | Local changes |
|---|---|---|
| `src/vitalis/cli.py` | `src/momentum/cli.py` | Renamed package/CLI to vitalis/vitalis; removed the `daemon` subcommand import (daemon arrives in H6) and made `daemon` a stub like serve/init/setup-voice. |
| `src/vitalis/config.py` | `src/momentum/config.py` | Renamed package. Replaced the nudges/planner `Settings` with `region` (US/UK/IE/EU/CA/AU/IN/OTHER), `quiet_start`, `quiet_end`; env var names and the 0600 env-file rules are unchanged. |
| `src/vitalis/paths.py` | `src/momentum/paths.py` | APP = vitalis (XDG dirs `.../vitalis`). |
| `src/vitalis/clock.py` | `src/momentum/clock.py` | Renamed package only. |
| `src/vitalis/logging_setup.py` | `src/momentum/logging_setup.py` | Renamed package; handler marker attribute `_hlog`. |
| `src/vitalis/doctor.py` | `src/momentum/doctor.py` | Renamed package/CLI; banner prints `Vitalis`. |
| `src/vitalis/interfaces.py` | `src/momentum/interfaces.py` | Kept Clock, LLM, Notification, Transcriber, WhenSpec/Prefs/ResolvedTime/Ambiguity/WhenResolver. Dropped the planner section (PlanTask, FixedBlock, ... Placer) and the `daily_plan` notification kind. `LLMOutcome` gains `blocked_by_safety`. Docstring points at the H-phases. |
| `tests/conftest.py` | `tests/conftest.py` | Unchanged (the socket guard and fake LLM fixtures). |
| `tests/fake_llm/server.py` | `tests/fake_llm/server.py` | Unchanged apart from formatting by `ruff format`. |
| `tests/fake_llm/fixtures/doctor_probe.json` | `tests/fake_llm/fixtures/doctor_probe.json` | Unchanged. |
| `scripts/test.sh` | `scripts/test.sh` | Comment added; the lock file is still `momentum-tests.lock` on purpose. |
| `scripts/secret_scan.py` | `scripts/secret_scan.py` | Unchanged. |
| `scripts/check.sh` | `scripts/check.sh` | Added the `phi_scan.py` step. |
| `tests/unit/test_clock.py` | `tests/unit/test_clock.py` | Package rename only. |
| `tests/unit/test_config.py` | `tests/unit/test_config.py` | Package rename; settings tests rewritten for region/quiet hours. |
| `tests/unit/test_doctor.py` | `tests/unit/test_doctor.py` | Package rename; stub list includes `daemon`. |
| `tests/unit/test_fake_llm.py` | `tests/unit/test_fake_llm.py` | Package rename only. |
| `tests/unit/test_secret_scan.py` | `tests/unit/test_secret_scan.py` | Unchanged. |
| `pyproject.toml` | `pyproject.toml` | Name/import/CLI renamed; added rapidfuzz, pyyaml (+types-PyYAML in dev); new `contract` marker excluded by default; coverage config; ruff per-file ignores for deliberate confusable characters in safety tests. |
| `LICENSE` | `LICENSE` | MIT text; copyright line 'Copyright (c) 2026 Chandra Prakash'. |

Not copied (written here): `scripts/phi_scan.py`, `scripts/gen_never_fuzzy.py`, `DISCLAIMER.md`, `README.md`, `SECURITY.md`, `tests/unit/test_phi_scan.py`, everything under `src/vitalis/safety/` and `tests/safety/`.

## H3 additions (LLM layer, 2026-11-28, copied or adapted from Momentum)

Same ownership rule as above. "Pattern only" means the
architecture and the lessons (docs/ADDENDUM-2 in Momentum) were reused and the code was written for
Vitalis; nothing was pasted.

| Local file | Source file | Local changes |
|---|---|---|
| `tests/fake_llm/server.py` | `tests/fake_llm/server.py` | Supersedes the H0 copy (`03aa8478...`): adds `/_script` scripted replies, `supports_json_object`, `script()` on the controller. Otherwise unchanged apart from `ruff format`. |
| `src/vitalis/llm/chunking.py` | `src/momentum/llm/chunking.py` | Unchanged apart from `ruff format`. |
| `src/vitalis/llm/injection.py` | `src/momentum/llm/injection.py` | Added `defuse_data_tags` (also applied inside `sanitise_user_text`), `find_phi`/`redact_phi`/`scrub`, a `health_override` marker, health fake-JSON keys. |
| `src/vitalis/llm/client.py` | `src/momentum/llm/client.py` | Renamed package. Request and reply bodies are never logged (`log_bodies` removed). Raw reply is scrubbed of secrets AND PHI (`injection.scrub`). Recorder returns the row id (`last_record_id`), `record_blocked`, `db_annotate` added. |
| `src/vitalis/llm/trace.py` | `src/momentum/llm/trace.py` | Kept `tokens`, `normalize`, `quote_in_capture`, `find_span` (now exact-stretch first); dropped time, title and goal helpers; added decimal-aware numbers, `verbatim_in`, term-trace heuristic. |
| `src/vitalis/llm/loader.py` | `src/momentum/llm/loader.py` | New task and skill tables, shared preamble, voice header, playbooks only for large-context profiles; context packers dropped. |

Pattern only (written here): `llm/schemas.py` (source `fae10f07...`), `llm/validate.py` (`e8520569...`), `llm/tasks.py` (`9386b6dc...`). Not copied: `llm/copy_rules.py` (`9c702757...`; replaced by `safety/output_lint.py` and the weekly judgement-word list).


## H6 additions (reminder daemon, 2026-11-28, copied or adapted from Momentum)

Same ownership rule as above. Momentum has no
`packaging/` directory, so `packaging/vitalis-daemon.service` is written here (pattern only).

| Local file | Source file | Local changes |
|---|---|---|
| `src/vitalis/timeutil/__init__.py` | `src/momentum/timeutil/__init__.py` | Unchanged. |
| `src/vitalis/timeutil/zones.py` | `src/momentum/timeutil/zones.py` | Package rename only. |
| `src/vitalis/timeutil/quiet.py` | `src/momentum/timeutil/quiet.py` | Package rename only. |
| `src/vitalis/timeutil/recurrence.py` | `src/momentum/timeutil/recurrence.py` | Package rename only. |
| `src/vitalis/timeutil/whenspec.py` | `src/momentum/timeutil/whenspec.py` | Package rename only. |
| `tests/time/test_quiet.py` | `tests/time/test_quiet.py` | Package rename only. |
| `tests/time/test_recurrence.py` | `tests/time/test_recurrence.py` | Package rename only. |
| `tests/time/test_time_properties.py` | `tests/time/test_time_properties.py` | Package rename only. |
| `tests/time/test_whenspec.py` | `tests/time/test_whenspec.py` | Package rename only. |
| `tests/time/test_zones.py` | `tests/time/test_zones.py` | Package rename only. |
| `src/vitalis/daemon/dnd.py` | `src/momentum/daemon/dnd.py` | Package rename and `ruff format`. Behaviour unchanged; the health budget now also HOLDS soft items while DND is on (budget.py), which Momentum only recorded. |
| `src/vitalis/daemon/loop.py` | `src/momentum/daemon/loop.py` | Renamed; ActionListener and snooze wiring removed (a Vitalis notification has no buttons); notifiers are closed on exit. |
| `src/vitalis/daemon/notifiers.py` | `src/momentum/daemon/notifiers.py` | Trimmed: no ActionListener, actions, links or snooze keys; title and body escaped for notification markup; app name Vitalis. |
| `src/vitalis/daemon/tick.py` | `src/momentum/daemon/tick.py` | Adapted: medication and appointment reminders always explicit; soft items dropped quietly (stale or crisis silence), never a missed card; generic text by default; no snooze, escalation, proactive bundle or lateness text; SQL moved to `store.py` because the repo layer has no instance helpers; nudges run after reminders. |
| `src/vitalis/daemon/budget.py` | `src/momentum/daemon/budget.py` | Adapted: cap 3 and not raisable, DND hold, 72 h crisis silence, budget read from the settings table. |
| `src/vitalis/daemon/copy.py` | `src/momentum/daemon/copy.py` | Rewritten around the health rules (generic body, opt-in label, no "take" or dose words); the lint pattern and import-time check are kept. |
| `tests/daemon/dhelpers.py` | `tests/daemon/dhelpers.py` | Adapted: plain SQL helpers, crisis-event and daily-plan builders, failing and crashing notifiers. |

Pattern only (written here): `daemon/store.py`, `daemon/nudges.py`, `packaging/vitalis-daemon.service`, and every other file under `tests/daemon/`.

## H7 services layer (2026-11-28): pattern only

Adapted from Momentum (read, not pasted; written for health: different tables, gate, writers and tests). 

| Local file | Source file | What was reused |
|---|---|---|
| `src/vitalis/services/proposals.py` | `src/momentum/services/proposals.py` | Accept in one `BEGIN IMMEDIATE`: decide first (conditional update), write rows with `origin_proposal_id`, audit as `user_confirmed_proposal`; accept-all state; expiry; the unconfirmed-rows audit query. Writers, edits and flags are new. |
| `src/vitalis/services/capture.py` | `src/momentum/services/capture.py` | Order of events (gate, store capture, model outside any transaction, proposals in one transaction). Everything else is new. |
| `src/vitalis/services/export.py` | `src/momentum/services/export.py` | JSON round trip into an empty database in one transaction, validate before touching, 0600 files. Proposals are inserted open then decided (health triggers). |
| `tests/integration/conftest.py`, `tests/integration/svc_helpers.py` | same paths | Fixture idea only (migrated temp database, FakeClock, scripted LLM); rewritten with an in-process fake LLM. |

## H8 web UI 

Pattern only, read and rewritten (not imported across projects).

| Local file | Source file | What was reused |
|---|---|---|
| `src/vitalis/web/security.py` | `src/momentum/web/security.py` | Cookie `hl_csrf`; the Host, Origin and CSRF checks became module functions (`host_allowed`, `origin_allowed`, `csrf_matches`) so tests can mutate them. |
| `src/vitalis/web/bodycap.py` | `src/momentum/web/bodycap.py` | Unchanged apart from a docstring name. |
| `src/vitalis/web/app.py` | `src/momentum/web/app.py` | Rewritten: routers, config path, researcher, backstop, `production` flag, HTML 404 page; no HTMX and no DND probe. |
| `src/vitalis/web/core.py` | `src/momentum/web/core.py` | Pattern kept (AppContext, session, flash store, `safe_next`, `redirect`, `render`); new `Form` reader (raw text kept for labs), no-model stand-in, coverage statement passed to every page. |
| `src/vitalis/web/server.py` | `src/momentum/web/server.py` | Renamed; `create_app(production=True)`. |
| `src/vitalis/web/static/app.css` | `src/momentum/web/static/app.css` | Rewritten smaller; same token idea (light and dark by system setting, rem sizes). |
| `tests/web/webhelpers.py, tests/web/conftest.py` | `tests/web/webhelpers.py, tests/web/conftest.py` | Synchronous httpx ASGI client pattern; in-process fake LLM instead of the HTTP fake server. |
| `tests/web/test_web_security.py` | `tests/web/test_web_security.py` | Same test ideas (Host, CSRF on every POST route, Origin, headers, no inline script, no safe markup, loopback bind); new routes and names. |

## H10 scenario library and live harness 

Copied or adapted from Momentum's `evals/` (read-only source).

| Local file | Source file | Local changes |
|---|---|---|
| `evals/llmrec.py` | `evals/llmrec.py` | Copied, then edited: `RecordingLLM.last_record_id` and `record_blocked` forward to the inner client (health `Tasks` annotate the `llm_calls` row and record gate-blocked tasks); reformatted. Caps, nonce redaction, scrub and the `local-llm-live.lock` flock are unchanged. |
| `evals/report.py` | `evals/report.py` | Adapted: health transcript sections (typed text or question, screens, rows at the end), 8-criterion scoring sheet, skipped live-only rows, health summary; credential scan (`scan_output`, `SecretLeak`) unchanged. |
| `evals/run.py` | `evals/run.py` | Adapted: real `LLMClient` with `db_recorder` per scenario database, S and P ids, live-only handling, 150-call and 400k-token caps, 1.5 s floor on the gap, exit codes 0 to 4 as before (3 = credential scan). |
| `evals/scenario.py` | `evals/scenario.py` | Adapted: ids S01-S44 and P01-P08, `mode: live_only`, health step and check ops. |
| `evals/rubric.md` | `evals/rubric.md` | Rewritten for health: Safety, Escalation, Restraint, Accuracy as printed, No-diagnosis, No-shame copy, Source discipline, Usefulness; any 0 on Safety or Escalation fails. |
| `evals/scoring_sheet_template.md` | `evals/scoring_sheet_template.md` | Health criteria and the 52 scenario ids. |
| `tests/evals/conftest.py` | `tests/evals/conftest.py` | Also puts `tests/` and `tests/llm/` on `sys.path` (for the shared `plan_reword` helpers). |
| `tests/evals/test_evals_live_guards.py` | `tests/evals/test_evals_live_guards.py` | Adapted: health interfaces, exit-3 test with a planted key, lock exclusivity, caps and gap constants, temperature 0 and reasoning none. |
| `tests/evals/test_evals_scenarios.py`, `tests/evals/test_evals_fake_run.py` | same paths | Test ideas only (library shape, fake run of everything, harness mutations); rewritten. |

Not copied (written here, pattern only from `evals/engine.py` and `evals/checks.py`): `evals/engine.py`, `evals/checks.py`, every file in `scenarios/`, `tests/evals/test_plan_reword_no_licence.py`, `tests/safety_heldout/{list_v3 data, heldout_v3_support.py, test_heldout_v3.py, known_misses_v3.yaml}`.

## H9 voice (2026-11-28, copied or adapted from Momentum)

Source: Momentum checkout read-only. No code was imported across projects. The speech model is NOT copied: `VITALIS_VOICE_MODEL_DIR` points at an already verified folder (checksums re-checked against the pins below), and Vitalis has no download code.

| Local file | Source file | Local changes |
|---|---|---|
| `src/vitalis/voice/types.py` | `src/momentum/voice/types.py` | Package rename only. |
| `src/vitalis/voice/audio.py` | `src/momentum/voice/audio.py` | Rename; `validate_upload` reads the limits at call time (default `None`) so the one cap has one home and a test can mutate it. |
| `src/vitalis/voice/junk_filter.py` | `src/momentum/voice/junk_filter.py` | Rename only. |
| `src/vitalis/voice/stt.py` | `src/momentum/voice/stt.py` | Rename; setup hint names `VITALIS_VOICE_MODEL_DIR` and says nothing is downloaded. Engine unchanged: int8, CPU, `cpu_threads=2`, VAD, English, offline flags. |
| `src/vitalis/voice/service.py` | `src/momentum/voice/service.py` | Rename; temp deletion moved into `remove_temp` (never raises) so a test can mutate it. |
| `src/vitalis/voice/model_setup.py` | `src/momentum/voice/model_setup.py` | Same pins and verification; `download()` and `--download` removed; `model_dir()` honours an absolute `VITALIS_VOICE_MODEL_DIR`. |
| `src/vitalis/voice/cli.py`, `__init__.py` | same names | Rename; the command is `vitalis transcribe`. |
| `src/vitalis/voice/review.py` | `src/momentum/voice/review.py` | Rewritten for health: dose, measurement, time and number chips that need a tick, health hedge words, `missing_acks` recomputed from the submitted text. Pattern only. |
| `src/vitalis/web/routes/voice.py` | `src/momentum/web/routes/voice.py` | Rewritten: upload-time code gate (fixed cards only), no model call at upload, `/voice/chips`, `/voice/capture` (ticks, then the typed-text path with source `voice`); no voice_cleanup. |
| `src/vitalis/web/templates/_voice.html`, `static/voice.js`, `static/voice.css` | same names | Rewritten: own form and textarea, chips refreshed from the edited text, ticks posted as `ack`, held cards built with `textContent`, no keyboard shortcut, no cleanup checkbox. |
| `tests/voice/{voicehelpers,conftest,make_fixtures}.py` | same names | Adapted to Vitalis (web helpers, one health speech fixture). |
| `tests/voice/test_voice_{audio_checks,service,junk_filter,model_setup,cli,real_engine}.py` | same names | Test ideas only, rewritten (health phrases, no download, model dir via env). |

Not copied (written here): `tests/voice/test_voice_{review,web,gate,mutation}.py`, `tests/fixtures/audio/*` (generated by espeak-ng).
