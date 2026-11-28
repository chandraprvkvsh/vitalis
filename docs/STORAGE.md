# Storage (phase H2)

What the database layer guarantees, what it does not, and where each guarantee is tested. Code is in `src/vitalis/db/`, tests in `tests/unit/db/`. Schema design is in PLAN section 4; this file records what was built and where it differs.

## Files and permissions
- `db/connection.py`: SQLite in WAL mode, `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=NORMAL`, `secure_delete=ON`, autocommit with explicit `BEGIN IMMEDIATE` (`write_tx`). One connection per thread.
- The database file and its `-wal`, `-shm` and `-journal` files are 0600, whatever the umask. A directory that `connect` creates is 0700. An existing parent directory is only tightened when `harden_dir=True`, which `connect_default()` (the XDG data directory) sets. Never chmod a directory we did not create.
- A symlinked or non-regular database path is refused (`UnsafeDatabasePathError`).
- Disk encryption is still the real protection at rest (PLAN section 4, "Encryption at rest"). File modes only keep other local users out.

## Migrations
- `db/migrate.py`: files `NNNN_name.sql`, numbered without gaps, each applied with its `user_version` bump in one `BEGIN IMMEDIATE`. A backup (sqlite backup API, 0600, in a 0700 `backups/`) is taken before any migration touches a non-empty database.
- Downgrade refusal: a database whose `user_version` is higher than the newest packaged migration raises `SchemaTooNewError` before anything is read, written or backed up. There are no down migrations.
- `open_database()` (in `db/__init__.py`) is the one entry point for the web process and the daemon.

## Schema decisions (`0001_init.sql`)
- Health text is stored as stated (`*_as_stated`) or as printed (`*_as_printed`). Lab rows keep analyte, value, unit, printed range and printed flag exactly. `value_num` and `comparator` exist for charts only and are filled by a later parser. There is no computed flag, normal-range bound or interpretation column.
- Banned names: a test fails if any column name contains the whole word diagnosis, diagnose, prescribe, dose_recommendation, target_calories or target_weight (plus close variants such as diagnosed, calorie_target, weight_target, abnormal, interpretation). Matching is by whole underscore-separated words, so `prescriber_as_stated` (who prescribed it, as the user said) is allowed.
- Confirm gate (differs from Momentum, which only checked rows that cited a proposal): every record table that a model could write to has `origin` (`user` or `llm`) and `origin_proposal_id`. A `BEFORE INSERT` trigger aborts with `unconfirmed proposal` when `origin='llm'` or a proposal is cited and that proposal is not `accepted` or `edited`. So a model-originated row with no proposal at all is also refused. `origin` and `origin_proposal_id` are write-once (no backfill, change, clear or relabel). Proposals must be inserted as `proposed`, and a decision is final.
- The gated tables: conditions, goals, issues, medications, symptom_log, diet_log, diet_notes, activity_log, sleep_log, mood_log, lab_results, measurements, habits, appointments, clinician_questions, reminders. Child tables (diet_items, med_events, habit_events) are not gated; they hang off a gated parent.
- `repo.llm_rows_without_accepted_proposal()` is the audit query for "0 LLM rows without an accepted proposal". It is dynamic: any table with both columns is checked.
- `safety_events.excerpt_hash` must be 64 lowercase hex characters (a CHECK), and `repo.record_safety_event` refuses anything else. Raw text cannot be stored there.
- `search_log` holds the minimised outgoing query (1 to 500 characters), a summary of redaction counts (not removed text), the source URLs and the outcome. It has no column for the user's own question. This replaces PLAN's `searches.question_local`.
- Soft delete (`deleted_utc`) on the record tables; `list_rows` hides soft-deleted rows unless asked. `sleep_log` allows one live row per night (partial unique index).
- Tables in PLAN that are not in 0001 because their phase owns them: `food_cache`, `answers`, `answer_claims`, `claim_sources` (H4, H5). `diet_items` therefore has no `food_ref_id` yet. Added beyond PLAN's list: `issues`, `diet_notes`, `mood_log`, `search_log`.

## Migration 0002 (`0002_plans.sql`, 2026-11-28)
One additive, forward-only migration. It is the only migration the plan work needs; ADDENDUM-1 section 4 called the plan tables "0003", this file supersedes that numbering. `tests/unit/db/test_db_migrate.py` changed in one line (`applied == (1,)` became `(1, 2)`); everything else about that file is as before.
- `profile` is rebuilt (copy to a scratch table, drop, create, copy back): `pregnancy_status` accepts the old values plus `breastfeeding`, `planning`, `none`, `prefer_not_to_say`, `unknown`; new nullable `sex` (`female`, `male`, `other`, `prefer_not_to_say`, `unknown`) and `age_band` (`18-64`, `65+`, `prefer_not`). Existing rows keep every value; new columns are NULL.
- `proposals` is rebuilt the same way: `origin` gains `plan`; `kind` gains `food_pattern_suggestions`, `activity_plan`, `activity_step_offer`, `sleep_suggestions`, `daily_actions`. Foreign keys into `proposals` are deferred for the rebuild (`PRAGMA defer_foreign_keys`) and checked at commit. The two proposal triggers and `ix_prop_status` are recreated with the 0001 text; a test compares every 0001 trigger and index byte for byte after migrating a populated 0001 database.
- New tables: `plans` (area nutrition, activity, sleep or daily; `origin_proposal_id` NOT NULL and UNIQUE; the same confirm-gate and write-once triggers as the record tables; one extra trigger requires the proposal to have origin `plan` and the matching kind), `plan_items` (source id, URL, verbatim quoted line, checked-on date, text; only `user_state` ticked/skipped/none and `decided_utc` can change after insert), `activity_levels` (append-only; each row needs an accepted `plan` proposal of kind `activity_plan` or `activity_step_offer`; `level_id` counts from 0; `change_kind` start, increase or reduce), `plan_adaptations` (adaptation hold, reduce_offered or frozen plus a reason code of lowercase letters, digits, underscore and dot, at most 40 characters; the repo layer also checks the code against `ADAPTATION_REASON_CODES`), `plan_progress_snapshots` (integer counts, typeof-checked, one row per plan and week).
- No plan table has a calorie, weight, macro, dose or heart-rate column. `test_db_schema.py` runs the old banned-name pattern over every table and a stricter pattern over the plan tables.
- Limit: the reason-code CHECK stops sentences, not a single free word; the fixed code list in `plan_repo.py` is what keeps free text out. The ceiling (150 minutes, 2 strength days) and the 14-day step interval are not in SQL: `plans.activity.accept_step` checks them, and the database only guarantees that a level cannot exist without an accepted proposal and that a weekly plan cannot change the level.
- `db/plan_repo.py`: `save_plan_proposal`, `save_step_offer_proposal`, `accept_plan_proposal` and `accept_step_offer` (each decides the proposal and writes plan, items, level and `audit_log` rows in one `BEGIN IMMEDIATE`; audit diffs hold ids and counts, never plan text; a failure rolls everything back), `load_plan`, `active_plan`, `activity_levels`, `set_item_state`, `record_adaptation`, `record_progress_snapshot`. Accepting a weekly plan marks the previous active plan of that area `superseded`. A topics-to-discuss plan is never saved (`PlanNotAcceptableError`).
- `db/plan_inputs.py`: `read_activity_inputs(conn, clock)` (read-only; the module docstring has the source of each `ActivityInputs` field and what stays at its default), plus `save_activity_plan` and `save_nutrition_plan`, which turn a generated plan into an open proposal. Sleep and daily plans have no converter yet (the table layer supports them).
- Export and forget need no code change (both walk every table in `sqlite_master`); tests now seed the plan tables and check the export lists them, and that the marker text is absent from the database and WAL bytes after forget.
- Downgrade: a version 2 database opened by code that knows only 0001 raises `SchemaTooNewError` before any read or write. The pre-migration backup (`app-1-<UTC>.db`) is taken before 0002 touches a non-empty database.

## Export and forget
- `repo.export_all(conn, dest, now_utc)`: every table, soft-deleted rows included, as JSON with a notice that the file holds health information. Mode 0600 from creation (temp file, fsync, rename), refuses to overwrite unless `overwrite=True`, refuses a symlink destination.
- `repo.forget_everything(conn, confirm=FORGET_PHRASE)`: the phrase must match exactly (`"FORGET EVERYTHING"`); a bool or similar raises `ConfirmationRequiredError`. It deletes every row of every table in one transaction (foreign keys off for the delete, checked after), runs `wal_checkpoint(TRUNCATE)`, `VACUUM`, checkpoints again, overwrites with zeros and removes migration backups (`app-<n>-<UTC>.db` files only) and removes the safety-event HMAC key so a fresh one is made. The schema and `user_version` stay.
- Limit: zeroing and VACUUM clear the database and WAL files. They cannot reach old blocks that an SSD's wear levelling kept, or copies the user made (exports, filesystem snapshots, backups elsewhere). A test proves the marker text is gone from the db and WAL bytes, with a control test showing a plain DELETE leaves it.

## Not built in this phase (outside the H2 file list)
- `units.py`, `labparse.py` and `timeutil/` (PLAN section 3.2 lists them under H2). Nothing in the schema depends on them.
- The SQLCipher check (licence, wheel for Python 3.12, WAL and backup behaviour) is still UNVERIFIED.
- Weekly automatic backups (only the pre-migration backup exists).

## Copy manifest (for REUSE.md; Momentum source hashes taken 2026-11-27)
| Local file | Source | Source sha256 | Local changes |
|---|---|---|---|
| `db/connection.py` | `momentum/db/connection.py` | `caa751e171ea51a686aec1c191c6218faa09f9700f42e1bb7fd625f06043002b` | Mode enforcement for existing files and WAL files, symlink refusal, `secure_delete`, `connect_default`. |
| `db/migrate.py` | `momentum/db/migrate.py` | `916801d1f1c1c52ccfea766cee928a19219300b4db547095e8446884ebb30f96` | Package path and docstring only. |
| `db/repo.py` | `momentum/db/repo.py` | `b34de52067da08ad734952785ccfe2c5f9d75deaa16279d8063e20c03950ce69` | Generic helpers kept; health wrappers, soft delete, export, forget, safety and search log writers, audit query are new. Scheduler functions (claim, snooze) are left for H6. |
| `db/migrations/0001_init.sql` | `momentum/db/migrations/0001_init.sql` | `f2de9dfbe7b795fdf7a9ab45292ddf00aa43d3ce708ecb11d8b533a0dcd583a4` | New schema; only the trigger idea and the reminder tables are carried over. |

## Migration 0003 (`0003_plan_integrity.sql`, 2026-11-28)

Additive triggers and one unique index (`ux_activity_levels_proposal`); no table is rebuilt. Plan items must match the
accepted proposal payload; levels must match the proposal they cite (start level, step direction, target, base),
follow each other, rise by at most 10 minutes and 1 strength day at least 14 days after the previous level; plan items
and levels cannot be deleted (`forget_everything` drops and restores the two guards in its own transaction); a plan
proposal cannot be the origin of a record in a confirm-gated table. The settings row `ed_sticky` (timestamps only)
holds the eating-disorder flag; `forget_everything` removes it with every other row.
