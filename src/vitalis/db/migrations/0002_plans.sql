-- 0002_plans: widen profile and proposal CHECKs, add the plan tables (docs/STORAGE.md, 'Migration 0002').
--
--  * profile: pregnancy_status accepts the intake vocabulary (old values stay valid), plus `sex` and `age_band`.
--    The table is rebuilt (copy, drop, create, copy back) because SQLite cannot change a CHECK in place.
--  * proposals: `origin` gains 'plan' and `kind` gains the plan kinds. Rebuilt the same way; ids, data, the two
--    proposal triggers and the index are recreated with the same text as 0001. Foreign keys that point at proposals
--    are deferred for the rebuild and checked when the migration commits.
--  * plans, plan_items, activity_levels, plan_adaptations, plan_progress_snapshots. A plan cannot exist without an
--    accepted plan proposal; a level cannot exist without an accepted activity proposal. Plan tables hold no
--    calorie, weight, dose or heart-rate column; adaptations hold a reason code, snapshots hold counts.

PRAGMA defer_foreign_keys=ON;

CREATE TABLE _mig_profile_old AS SELECT * FROM profile;
DROP TABLE profile;
CREATE TABLE profile(id INTEGER PRIMARY KEY CHECK(id=1), display_name TEXT,
  adult_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(adult_confirmed IN(0,1)),
  region TEXT NOT NULL DEFAULT 'US' CHECK(region IN('US','UK','IE','EU','CA','AU','IN','OTHER')),
  pregnancy_status TEXT NOT NULL DEFAULT 'not_set'
    CHECK(pregnancy_status IN('not_set','not_pregnant','pregnant','trying','postpartum','prefer_not',
      'breastfeeding','planning','none','prefer_not_to_say','unknown')),
  log_light INTEGER NOT NULL DEFAULT 1 CHECK(log_light IN(0,1)),
  weight_logging INTEGER NOT NULL DEFAULT 0 CHECK(weight_logging IN(0,1)),
  nutrition_panel INTEGER NOT NULL DEFAULT 0 CHECK(nutrition_panel IN(0,1)),
  ed_caution_until_utc INTEGER, llm_paused_reason TEXT, updated_utc INTEGER NOT NULL,
  sex TEXT CHECK(sex IS NULL OR sex IN('female','male','other','prefer_not_to_say','unknown')),
  age_band TEXT CHECK(age_band IS NULL OR age_band IN('18-64','65+','prefer_not')));
INSERT INTO profile(id, display_name, adult_confirmed, region, pregnancy_status, log_light, weight_logging,
  nutrition_panel, ed_caution_until_utc, llm_paused_reason, updated_utc)
  SELECT id, display_name, adult_confirmed, region, pregnancy_status, log_light, weight_logging,
  nutrition_panel, ed_caution_until_utc, llm_paused_reason, updated_utc FROM _mig_profile_old;
DROP TABLE _mig_profile_old;

CREATE TABLE _mig_proposals_old AS SELECT * FROM proposals;
DROP TABLE proposals;
CREATE TABLE proposals(id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL, capture_id INTEGER REFERENCES captures(id),
  origin TEXT NOT NULL CHECK(origin IN
    ('capture','intake','diet_parse','appointment_prep','habit_builder','review','ask','plan')),
  kind TEXT NOT NULL CHECK(kind IN('symptom','medication','supplement','meal','exercise','sleep','mood','lab','vital',
    'appointment','condition','issue','goal','habit','clinician_question','reminder','context_update','diet_note',
    'note','food_pattern_suggestions','activity_plan','activity_step_offer','sleep_suggestions','daily_actions')),
  payload_json TEXT NOT NULL, source_quote TEXT NOT NULL, span_start INTEGER, span_end INTEGER, confidence REAL,
  flags_json TEXT,
  status TEXT NOT NULL DEFAULT 'proposed' CHECK(status IN('proposed','accepted','edited','rejected','expired')),
  llm_call_id INTEGER REFERENCES llm_calls(id), created_utc INTEGER NOT NULL, decided_utc INTEGER);
INSERT INTO proposals(id, batch_id, capture_id, origin, kind, payload_json, source_quote, span_start, span_end,
  confidence, flags_json, status, llm_call_id, created_utc, decided_utc)
  SELECT id, batch_id, capture_id, origin, kind, payload_json, source_quote, span_start, span_end,
  confidence, flags_json, status, llm_call_id, created_utc, decided_utc FROM _mig_proposals_old;
DROP TABLE _mig_proposals_old;
CREATE INDEX ix_prop_status ON proposals(status, created_utc);
CREATE TRIGGER trg_proposals_start_proposed BEFORE INSERT ON proposals
WHEN NEW.status<>'proposed' OR NEW.decided_utc IS NOT NULL
BEGIN SELECT RAISE(ABORT,'proposal must start as proposed'); END;
CREATE TRIGGER trg_proposals_decision_final BEFORE UPDATE OF status ON proposals
WHEN OLD.status<>'proposed' AND NEW.status IS NOT OLD.status
BEGIN SELECT RAISE(ABORT,'proposal decision is final'); END;

CREATE TABLE plans(id INTEGER PRIMARY KEY,
  area TEXT NOT NULL CHECK(area IN('nutrition','activity','sleep','daily')),
  week_start TEXT NOT NULL CHECK(week_start GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  ruleset_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN('active','superseded','ended')),
  origin TEXT NOT NULL DEFAULT 'plan' CHECK(origin='plan'),
  origin_proposal_id INTEGER NOT NULL UNIQUE REFERENCES proposals(id),
  created_utc INTEGER NOT NULL, updated_utc INTEGER NOT NULL, ended_utc INTEGER);
CREATE INDEX ix_plans_area ON plans(area, status);
CREATE TRIGGER trg_plans_confirm_gate BEFORE INSERT ON plans
WHEN (NEW.origin='llm' OR NEW.origin_proposal_id IS NOT NULL) AND NOT EXISTS
 (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_plans_proposal_kind BEFORE INSERT ON plans
WHEN NOT EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan' AND kind=
 CASE NEW.area WHEN 'nutrition' THEN 'food_pattern_suggestions' WHEN 'activity' THEN 'activity_plan'
  WHEN 'sleep' THEN 'sleep_suggestions' ELSE 'daily_actions' END)
BEGIN SELECT RAISE(ABORT,'proposal is not a plan proposal for this area'); END;
CREATE TRIGGER trg_plans_origin_immutable BEFORE UPDATE OF origin, origin_proposal_id ON plans
WHEN NEW.origin IS NOT OLD.origin OR NEW.origin_proposal_id IS NOT OLD.origin_proposal_id
BEGIN SELECT RAISE(ABORT,'origin is immutable'); END;

CREATE TABLE plan_items(id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  position INTEGER NOT NULL CHECK(position>=0),
  rule_id TEXT NOT NULL CHECK(length(rule_id) BETWEEN 1 AND 100),
  kind TEXT NOT NULL CHECK(length(kind) BETWEEN 1 AND 32 AND kind NOT GLOB '*[^a-z_]*'),
  text TEXT NOT NULL CHECK(length(text) BETWEEN 1 AND 1000),
  source_id TEXT NOT NULL CHECK(length(source_id)>0),
  source_url TEXT NOT NULL CHECK(source_url LIKE 'https://%' OR source_url LIKE 'http://%'),
  quoted_line TEXT NOT NULL CHECK(length(quoted_line)>0),
  checked_on TEXT NOT NULL CHECK(checked_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  user_state TEXT NOT NULL DEFAULT 'none' CHECK(user_state IN('none','ticked','skipped')),
  created_utc INTEGER NOT NULL, decided_utc INTEGER,
  CHECK((user_state='none')=(decided_utc IS NULL)),
  UNIQUE(plan_id, position));
-- Only the person's tick or skip may change after an item is written.
CREATE TRIGGER trg_plan_items_content_immutable
BEFORE UPDATE OF plan_id, position, rule_id, kind, text, source_id, source_url, quoted_line, checked_on, created_utc
ON plan_items
WHEN NEW.plan_id IS NOT OLD.plan_id OR NEW.position IS NOT OLD.position OR NEW.rule_id IS NOT OLD.rule_id
  OR NEW.kind IS NOT OLD.kind OR NEW.text IS NOT OLD.text OR NEW.source_id IS NOT OLD.source_id
  OR NEW.source_url IS NOT OLD.source_url OR NEW.quoted_line IS NOT OLD.quoted_line
  OR NEW.checked_on IS NOT OLD.checked_on OR NEW.created_utc IS NOT OLD.created_utc
BEGIN SELECT RAISE(ABORT,'plan item content is immutable'); END;

-- Level history: append-only. level_id counts from 0 (the first accepted level).
CREATE TABLE activity_levels(id INTEGER PRIMARY KEY,
  week TEXT NOT NULL CHECK(week GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  minutes INTEGER NOT NULL CHECK(typeof(minutes)='integer' AND minutes BETWEEN 1 AND 600),
  strength_days INTEGER NOT NULL CHECK(typeof(strength_days)='integer' AND strength_days BETWEEN 0 AND 7),
  level_id INTEGER NOT NULL UNIQUE CHECK(typeof(level_id)='integer' AND level_id>=0),
  change_kind TEXT NOT NULL CHECK(change_kind IN('start','increase','reduce')),
  set_on TEXT NOT NULL CHECK(set_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  set_by_accepted_proposal INTEGER NOT NULL REFERENCES proposals(id),
  created_utc INTEGER NOT NULL,
  CHECK((change_kind='start')=(level_id=0)));
CREATE TRIGGER trg_activity_levels_confirm_gate BEFORE INSERT ON activity_levels
WHEN NOT EXISTS (SELECT 1 FROM proposals WHERE id=NEW.set_by_accepted_proposal AND origin='plan'
 AND kind IN('activity_plan','activity_step_offer') AND status IN('accepted','edited'))
BEGIN SELECT RAISE(ABORT,'unconfirmed proposal'); END;
CREATE TRIGGER trg_activity_levels_append_only BEFORE UPDATE ON activity_levels
BEGIN SELECT RAISE(ABORT,'level history is append-only'); END;

-- Reason codes only (lowercase letters, digits, underscore, dot); the repo layer checks the code against a fixed list.
CREATE TABLE plan_adaptations(id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  adaptation TEXT NOT NULL CHECK(adaptation IN('hold','reduce_offered','frozen')),
  reason_code TEXT NOT NULL CHECK(length(reason_code) BETWEEN 1 AND 40 AND reason_code GLOB '[a-z]*'
    AND reason_code NOT GLOB '*[^a-z0-9_.]*' AND reason_code NOT GLOB '[0-9]*'),
  created_utc INTEGER NOT NULL);
CREATE INDEX ix_plan_adapt_plan ON plan_adaptations(plan_id, created_utc);

-- Counts only.
CREATE TABLE plan_progress_snapshots(id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  week_start TEXT NOT NULL CHECK(week_start GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  items_total INTEGER NOT NULL CHECK(typeof(items_total)='integer' AND items_total>=0),
  items_ticked INTEGER NOT NULL CHECK(typeof(items_ticked)='integer' AND items_ticked>=0),
  items_skipped INTEGER NOT NULL CHECK(typeof(items_skipped)='integer' AND items_skipped>=0),
  logged_minutes INTEGER NOT NULL DEFAULT 0 CHECK(typeof(logged_minutes)='integer' AND logged_minutes>=0),
  sessions_planned INTEGER NOT NULL DEFAULT 0 CHECK(typeof(sessions_planned)='integer' AND sessions_planned>=0),
  sessions_done INTEGER NOT NULL DEFAULT 0 CHECK(typeof(sessions_done)='integer' AND sessions_done>=0),
  created_utc INTEGER NOT NULL,
  UNIQUE(plan_id, week_start),
  CHECK(items_ticked+items_skipped<=items_total));
