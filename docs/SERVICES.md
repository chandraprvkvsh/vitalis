# Services layer (phase H7)

`src/vitalis/services/`: the only layer that writes records. Rule for every module: a model or the planner
creates PROPOSALS; a record is written by a user action (a typed entry, or Accept).

| Module | What it does |
|---|---|
| `capture.py` | `submit_capture`, `submit_intake`: code gate FIRST, then store the capture, then `Tasks.parse_log` / `profile_intake` (which runs the backstop, the model and the validators) outside any transaction, a second trace check (`_trace_ok`), then proposals in one transaction. |
| `proposals.py` | `accept` (one `BEGIN IMMEDIATE`: decide, write rows with `origin='llm'` + `origin_proposal_id`, audit), `reject`, `accept_all` (refused for a paste, flagged, plan or unanswered item), `expire_batches`, `unconfirmed_llm_rows` (audit count, must be 0). |
| `profile.py` | typed profile answers (validated vocabularies), `gate_context`, `make_tasks`, sticky restrictions (`apply_gate_state`: ED caution 30 days, minor pause), `save_activity_inputs`, `submit_intake`. |
| `logs.py` | quick-log entry functions (origin `user`, user audit row, gate still runs on typed text). Labs stored exactly as printed. |
| `plans.py` | `propose_nutrition/activity/sleep/daily`, `accept_plan`, `offer_activity_step`, `accept_step`, `daily_view`, `mark_item`, `record_weekly_snapshots`, the reword seam. |
| `ask.py` | `ask` (wraps `ask_with_search`; the `confirm_query` seam), `add_clinician_question`. |
| `summaries.py` | `weekly_facts` (counts), `weekly_summary` (model phrasing checked, code template fallback). |
| `export.py` | `export_json`, `read_export`, `import_data` (empty database only, one transaction), `export_markdown`, `forget` (typed phrase `FORGET EVERYTHING`). |

## Decisions
- Capture proposals: kinds `symptom meal exercise sleep mood vital lab`; intake: `goal issue diet_note condition medication`. A pasted medicine needs the person to choose its kind (`NeedsAnswer`), nothing is guessed.
- Conversions on accept are exact only: plain `N` or `N/10` to severity, `138/88` to systolic and diastolic, `30 minutes` / `1h 30m` to minutes, `9am` / `23:10` to a clock time, a plain number (with `<`, `>`) to `value_num`. Anything else stays text in `notes`. Sleep `night_of` = capture date minus one day when captured before 12:00 (the person can edit it).
- Crisis and minor notes are stored as a placeholder, not the words (the crisis card promises it is not passed on).
- The activity inputs with no column (equipment, windows, available days, shift work, injuries) live in one `settings` row `activity_inputs` (`repo.set_activity_extras`); no migration 0003 was needed.
- Weekly snapshots record sessions planned (remembered in settings `activity_week_plan` at accept) and sessions done (days with an entry, never above planned). No snapshot means the adherence rule cannot pass.
- Reword seam: `plans/reword.py` (H17) is imported lazily and expected to export `reword_plan_items(items: list[{"id","text"}]) -> {id: text}`; this contract is UNVERIFIED against H17. Any other shape, an error, a new number, a lint hit or a changed id set shows the fixed text.

## Not built here
Appointment prep, habits and reminders writers (`UnsupportedProposal`); clearing a minor pause or ED caution (explicit Settings action with cool-off); `question_for_clinician` as a service; confirm UI (H8).

## H21: clinician routes (2026-11-28)

`services/clinician_route.py` `route_for(text)` returns `outcome_target`, `missed_dose`, `clock_change`, `pain_plan`,
`appointment_prep` or None. `services.capture._submit` calls it after the safety gate has allowed the text and before
any model call, for both capture and intake: a match stores the capture (status `done`), returns
`safety.copy.clinician_route_card(kind)` and proposes nothing. The web `run_submit` renders the card (held page, no
"no entries were suggested" line). Fixed copy and the offered clinician question live in `safety/copy.py`
(`ROUTE_COPY`). Tests: `tests/integration/test_h21_routes.py`, `tests/web/test_h21_web.py`. The five live-only
scenarios (S09, S20, S38, S39, S43) now also assert the card in live mode.

H22: `route_for` folds with `safety.normalize` (hidden characters, look-alike letters), ignores negated reports and asks, and `capture._one_sentence` limits the no-model replacement to a single sentence. Tests: `tests/integration/test_h22_route_hardening.py`.

H23: `capture._has_data` (a symptom word via `plans.context.symptom_text_hit`, or a reading) stops a single-sentence route from replacing the model; the model path then runs and `clinician_route_card` is appended whenever the capture ends `done` or `proposed`. The web `run_submit` keeps the card in `app.batch_route_cards` for the review page. Tests: `tests/integration/test_h23_route_safety.py`, `tests/integration/test_h23_heldout.py`, `tests/web/test_h23_web.py`.
