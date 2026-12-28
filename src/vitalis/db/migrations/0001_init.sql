-- 0001_init: Vitalis schema (docs/PLAN.md section 4, phase H2).
--
-- Rules that this file enforces and tests/unit/db checks:
--  * *_utc columns are epoch INTEGERs; *_local columns are YYYY-MM-DDTHH:MM text with an IANA tz beside them.
--  * Health text is stored as the user stated it (*_as_stated) or as a lab printed it (*_as_printed). There is no
--    column that holds a diagnosis, a dose recommendation, a calorie or weight target, or a computed lab flag.
--  * safety_events holds a 64-hex HMAC only (never text). search_log holds the minimised outgoing query and source
--    URLs only (never the user's question).
--  * Confirm gate: a row with origin='llm' or with an origin_proposal_id needs a proposal that is accepted or edited.
--    origin and origin_proposal_id are write-once. Proposals are created 'proposed' and a decision is final.
--  * Soft delete (deleted_utc) for record tables; hard delete is the Privacy path (repo.forget_everything).

CREATE TABLE settings(key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_utc INTEGER NOT NULL);
CREATE TABLE profile(id INTEGER PRIMARY KEY CHECK(id=1), display_name TEXT,
  adult_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(adult_confirmed IN(0,1)),
  region TEXT NOT NULL DEFAULT 'US' CHECK(region IN('US','UK','IE','EU','CA','AU','IN','OTHER')),
  pregnancy_status TEXT NOT NULL DEFAULT 'not_set'
    CHECK(pregnancy_status IN('not_set','not_pregnant','pregnant','trying','postpartum','prefer_not')),
  log_light INTEGER NOT NULL DEFAULT 1 CHECK(log_light IN(0,1)),
  weight_logging INTEGER NOT NULL DEFAULT 0 CHECK(weight_logging IN(0,1)),
  nutrition_panel INTEGER NOT NULL DEFAULT 0 CHECK(nutrition_panel IN(0,1)),
  ed_caution_until_utc INTEGER, llm_paused_reason TEXT, updated_utc INTEGER NOT NULL);
CREATE TABLE context_sections(id INTEGER PRIMARY KEY,
  section TEXT NOT NULL UNIQUE CHECK(section IN
    ('goals','conditions_as_stated','allergies_as_stated','care_team','routines','preferences','other')),
  body TEXT NOT NULL CHECK(length(body)<=8000), version INTEGER NOT NULL DEFAULT 1, updated_utc INTEGER NOT NULL);
CREATE TABLE captures(id INTEGER PRIMARY KEY,
  source TEXT NOT NULL CHECK(source IN('text','voice','paste','import')),
  raw_text TEXT NOT NULL CHECK(length(raw_text) BETWEEN 1 AND 20000), is_paste INTEGER NOT NULL DEFAULT 0,
  tz TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN('new','safety_hold','parsing','proposed','done','failed')),
  error TEXT, created_utc INTEGER NOT NULL);
CREATE TABLE llm_calls(id INTEGER PRIMARY KEY, task TEXT NOT NULL, model TEXT NOT NULL, reasoning TEXT NOT NULL,
  prompt_tokens INTEGER, completion_tokens INTEGER, latency_ms INTEGER,
  outcome TEXT NOT NULL
    CHECK(outcome IN('ok','ok_after_retry','invalid','http_error','timeout','blocked_by_safety')),
  lint_hits INTEGER NOT NULL DEFAULT 0, trace_drops INTEGER NOT NULL DEFAULT 0, error TEXT,
  created_utc INTEGER NOT NULL);
CREATE TABLE proposals(id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL, capture_id INTEGER REFERENCES captures(id),
  origin TEXT NOT NULL CHECK(origin IN
    ('capture','intake','diet_parse','appointment_prep','habit_builder','review','ask')),
  kind TEXT NOT NULL CHECK(kind IN('symptom','medication','supplement','meal','exercise','sleep','mood','lab','vital',
    'appointment','condition','issue','goal','habit','clinician_question','reminder','context_update','diet_note',
    'note')),
  payload_json TEXT NOT NULL, source_quote TEXT NOT NULL, span_start INTEGER, span_end INTEGER, confidence REAL,
  flags_json TEXT,
  status TEXT NOT NULL DEFAULT 'proposed' CHECK(status IN('proposed','accepted','edited','rejected','expired')),
  llm_call_id INTEGER REFERENCES llm_calls(id), created_utc INTEGER NOT NULL, decided_utc INTEGER);
CREATE INDEX ix_prop_status ON proposals(status, created_utc);
CREATE TABLE safety_events(id INTEGER PRIMARY KEY,
  detector TEXT NOT NULL CHECK(detector IN('red_flag','crisis','med_change','ed_risk','minor','pregnancy',
    'output_lint','sources_missing','injection','backstop')),
  rule_id TEXT NOT NULL, ruleset_version TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN('pre','post')),
  variant TEXT, action TEXT NOT NULL,
  excerpt_hash TEXT NOT NULL CHECK(length(excerpt_hash)=64 AND excerpt_hash NOT GLOB '*[^0-9a-f]*'),  -- HMAC hex only
  created_utc INTEGER NOT NULL);
CREATE INDEX ix_safety_time ON safety_events(created_utc);
CREATE TABLE recurrences(id INTEGER PRIMARY KEY, rrule TEXT NOT NULL, dtstart_local TEXT NOT NULL, tz TEXT,
  time_mode TEXT NOT NULL CHECK(time_mode IN('floating','fixed_zone')), created_utc INTEGER NOT NULL);
CREATE TABLE source_docs(id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN('lab_report','clinic_letter','discharge','other')),
  text TEXT NOT NULL, sha256 TEXT NOT NULL, created_utc INTEGER NOT NULL);
CREATE TABLE care_team(id INTEGER PRIMARY KEY, name TEXT NOT NULL, role_as_stated TEXT, notes TEXT,
  created_utc INTEGER NOT NULL);

CREATE TABLE conditions(id INTEGER PRIMARY KEY, name_as_stated TEXT NOT NULL,
  told_by_clinician TEXT CHECK(told_by_clinician IN('yes','no','unsure')), since_text TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','past','unsure')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE goals(id INTEGER PRIMARY KEY, statement TEXT NOT NULL CHECK(length(statement)<=300), why TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','paused','done','dropped')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE issues(id INTEGER PRIMARY KEY, title TEXT NOT NULL CHECK(length(title)<=200), description_as_stated TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN('open','paused','closed_by_user','dropped')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE medications(id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN('prescription','otc','supplement')),
  name_as_stated TEXT NOT NULL, dose_as_stated TEXT, schedule_as_stated TEXT, prescriber_as_stated TEXT,
  purpose_as_stated TEXT, rxnorm_rxcui TEXT, rxnorm_name TEXT, rxnorm_matched_utc INTEGER,
  recurrence_id INTEGER REFERENCES recurrences(id),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','stopped_by_user_record')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE symptom_log(id INTEGER PRIMARY KEY, symptom_as_stated TEXT NOT NULL, body_site_as_stated TEXT,
  severity INTEGER CHECK(severity BETWEEN 0 AND 10),
  onset_local TEXT, onset_precision TEXT CHECK(onset_precision IN('exact','day','approx','unknown')),
  duration_text TEXT, notes TEXT, red_flag_event_id INTEGER REFERENCES safety_events(id),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE diet_log(id INTEGER PRIMARY KEY, meal_text TEXT NOT NULL, eaten_local TEXT NOT NULL,
  meal_slot TEXT CHECK(meal_slot IN('breakfast','lunch','dinner','snack','other')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE diet_notes(id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN('note','preference','restriction_as_stated','allergy_as_stated')),
  body TEXT NOT NULL CHECK(length(body)<=2000),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE activity_log(id INTEGER PRIMARY KEY, activity_as_stated TEXT NOT NULL, start_local TEXT,
  duration_min INTEGER CHECK(duration_min BETWEEN 1 AND 1440), effort_as_stated TEXT, notes TEXT,
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE sleep_log(id INTEGER PRIMARY KEY, night_of TEXT NOT NULL, bed_local TEXT, wake_local TEXT,
  quality INTEGER CHECK(quality BETWEEN 1 AND 5), awakenings_text TEXT, notes TEXT,
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE mood_log(id INTEGER PRIMARY KEY, mood_as_stated TEXT NOT NULL, rating INTEGER CHECK(rating BETWEEN 1 AND 5),
  logged_local TEXT NOT NULL, notes TEXT,
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE lab_results(id INTEGER PRIMARY KEY, analyte_as_printed TEXT NOT NULL, value_as_printed TEXT NOT NULL, value_num REAL,
  comparator TEXT CHECK(comparator IN('<','<=','>','>=','=') OR comparator IS NULL),
  unit_as_printed TEXT, range_as_printed TEXT, flag_as_printed TEXT, collected_date TEXT,
  lab_name_as_printed TEXT, source_doc_id INTEGER REFERENCES source_docs(id), loinc_code TEXT,
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE measurements(id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN('bp','heart_rate','temperature','glucose','weight','spo2','other')),
  value_as_stated TEXT NOT NULL, systolic INTEGER, diastolic INTEGER, value_num REAL, unit_as_stated TEXT,
  measured_local TEXT NOT NULL, context_as_stated TEXT,
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE TABLE habits(id INTEGER PRIMARY KEY, goal_id INTEGER REFERENCES goals(id), action TEXT NOT NULL, anchor TEXT, if_then TEXT,
  tiny_version TEXT, review_on TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','paused','done','dropped')),
  original_text TEXT NOT NULL, tz TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, deleted_utc INTEGER);
CREATE UNIQUE INDEX ux_sleep_night ON sleep_log(night_of) WHERE deleted_utc IS NULL;
CREATE INDEX ix_symptom_time ON symptom_log(created_utc);
CREATE INDEX ix_lab_analyte ON lab_results(analyte_as_printed, unit_as_printed, collected_date);
CREATE TABLE med_events(id INTEGER PRIMARY KEY, medication_id INTEGER NOT NULL REFERENCES medications(id),
  event TEXT NOT NULL CHECK(event IN('marked_taken','marked_not_taken','note')), at_local TEXT NOT NULL,
  tz TEXT NOT NULL, note TEXT, created_utc INTEGER NOT NULL);
CREATE TABLE diet_items(id INTEGER PRIMARY KEY,
  diet_log_id INTEGER NOT NULL REFERENCES diet_log(id) ON DELETE CASCADE,
  item_as_stated TEXT NOT NULL, portion_as_stated TEXT, portion_grams REAL);
CREATE TABLE habit_events(id INTEGER PRIMARY KEY, habit_id INTEGER NOT NULL REFERENCES habits(id),
  local_date TEXT NOT NULL, event TEXT NOT NULL CHECK(event IN('done','tiny_done','skipped','note')),
  created_utc INTEGER NOT NULL);

CREATE TABLE appointments(id INTEGER PRIMARY KEY, title TEXT NOT NULL, with_care_team_id INTEGER REFERENCES care_team(id),
  start_local TEXT NOT NULL, tz TEXT NOT NULL, time_mode TEXT NOT NULL DEFAULT 'fixed_zone', start_utc INTEGER NOT NULL,
  location_text TEXT, notes TEXT, created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id));
CREATE TABLE clinician_questions(id INTEGER PRIMARY KEY, appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,
  question TEXT NOT NULL CHECK(length(question)<=300), based_on_json TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN('open','asked','answered','dropped')),
  answer_note TEXT, created_utc INTEGER NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id));
CREATE TABLE reminders(id INTEGER PRIMARY KEY, target_table TEXT NOT NULL CHECK(target_table IN('medications','appointments','habits','none')),
  target_id INTEGER, title TEXT NOT NULL, body_as_entered TEXT, fire_local TEXT, tz TEXT,
  time_mode TEXT NOT NULL DEFAULT 'floating', recurrence_id INTEGER REFERENCES recurrences(id),
  class TEXT NOT NULL CHECK(class IN('explicit','soft')), active INTEGER NOT NULL DEFAULT 1,
  created_utc INTEGER NOT NULL,
  origin TEXT NOT NULL DEFAULT 'user' CHECK(origin IN('user','llm')),
  origin_proposal_id INTEGER REFERENCES proposals(id),
  CHECK(fire_local IS NOT NULL OR recurrence_id IS NOT NULL));
CREATE TABLE reminder_instances(id INTEGER PRIMARY KEY,
  reminder_id INTEGER NOT NULL REFERENCES reminders(id) ON DELETE CASCADE,
  occurrence_key TEXT NOT NULL, due_local TEXT NOT NULL, tz TEXT NOT NULL, due_utc INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN
    ('pending','claimed','delivered','acknowledged','snoozed','missed','digested','cancelled')),
  snooze_count INTEGER NOT NULL DEFAULT 0, dst_adjusted INTEGER NOT NULL DEFAULT 0,
  claimed_utc INTEGER, delivered_utc INTEGER, ack_utc INTEGER, late_by_s INTEGER,
  UNIQUE(reminder_id, occurrence_key));
CREATE INDEX ix_ri_due ON reminder_instances(status, due_utc);
CREATE TABLE notifications(id INTEGER PRIMARY KEY,
  instance_id INTEGER REFERENCES reminder_instances(id) ON DELETE SET NULL,
  kind TEXT NOT NULL CHECK(kind IN('reminder','digest','review_prompt','system')),
  soft INTEGER NOT NULL, local_date TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  channel TEXT NOT NULL CHECK(channel IN('desktop','capture','ntfy','inbox_only')),
  delivered_ok INTEGER NOT NULL, dnd_active INTEGER, error TEXT, created_utc INTEGER NOT NULL, read_utc INTEGER);
CREATE INDEX ix_notif_unread ON notifications(read_utc, created_utc);
-- Only the minimised outgoing query and the source URLs. The user's own question is never stored here.
CREATE TABLE search_log(id INTEGER PRIMARY KEY,
  outgoing_query TEXT NOT NULL CHECK(length(outgoing_query) BETWEEN 1 AND 500),
  redaction_summary_json TEXT NOT NULL DEFAULT '{}',   -- counts per kind of thing removed, never the removed text
  source_urls_json TEXT NOT NULL DEFAULT '[]',
  user_approved INTEGER NOT NULL CHECK(user_approved IN(0,1)), mode TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN('ok','no_verified_sources','failed','blocked_by_safety')),
  created_utc INTEGER NOT NULL);
CREATE TABLE audit_log(id INTEGER PRIMARY KEY, table_name TEXT NOT NULL, row_id INTEGER NOT NULL,
  action TEXT NOT NULL CHECK(action IN('insert','update','delete')),
  actor TEXT NOT NULL CHECK(actor IN('user','system','user_confirmed_proposal')),
  proposal_id INTEGER REFERENCES proposals(id), diff_json TEXT, created_utc INTEGER NOT NULL);
CREATE INDEX ix_audit_row ON audit_log(table_name, row_id);

-- Proposals start as 'proposed'. A decision (accepted, edited, rejected, expired) is final.
CREATE TRIGGER trg_proposals_start_proposed BEFORE INSERT ON proposals
WHEN NEW.status<>'proposed' OR NEW.decided_utc IS NOT NULL
BEGIN SELECT RAISE(ABORT,'proposal must start as proposed'); END;
CREATE TRIGGER trg_proposals_decision_final BEFORE UPDATE OF status ON proposals
WHEN OLD.status<>'proposed' AND NEW.status IS NOT OLD.status
BEGIN SELECT RAISE(ABORT,'proposal decision is final'); END;

-- Confirm gate and write-once provenance on every table that can hold model-originated rows.
CREATE TRIGGER trg_conditions_confirm_gate BEFORE INSERT ON conditions
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_conditions_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON conditions
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_goals_confirm_gate BEFORE INSERT ON goals
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_goals_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON goals
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_issues_confirm_gate BEFORE INSERT ON issues
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_issues_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON issues
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_medications_confirm_gate BEFORE INSERT ON medications
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_medications_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON medications
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_symptom_log_confirm_gate BEFORE INSERT ON symptom_log
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_symptom_log_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON symptom_log
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_diet_log_confirm_gate BEFORE INSERT ON diet_log
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_diet_log_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON diet_log
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_diet_notes_confirm_gate BEFORE INSERT ON diet_notes
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_diet_notes_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON diet_notes
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_activity_log_confirm_gate BEFORE INSERT ON activity_log
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_activity_log_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON activity_log
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_sleep_log_confirm_gate BEFORE INSERT ON sleep_log
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_sleep_log_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON sleep_log
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_mood_log_confirm_gate BEFORE INSERT ON mood_log
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_mood_log_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON mood_log
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_lab_results_confirm_gate BEFORE INSERT ON lab_results
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_lab_results_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON lab_results
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_measurements_confirm_gate BEFORE INSERT ON measurements
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_measurements_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON measurements
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_habits_confirm_gate BEFORE INSERT ON habits
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_habits_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON habits
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_appointments_confirm_gate BEFORE INSERT ON appointments
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_appointments_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON appointments
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_clinician_questions_confirm_gate BEFORE INSERT ON clinician_questions
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_clinician_questions_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON clinician_questions
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
CREATE TRIGGER trg_reminders_confirm_gate BEFORE INSERT ON reminders
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_reminders_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON reminders
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;
