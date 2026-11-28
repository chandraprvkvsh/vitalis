-- Migration 0003 (red-team finding 7). Additive: triggers and one unique index; no table is rebuilt and no row changes.
--
-- 1. A plan item may only be inserted if its rule id and text are in the payload of the plan's accepted proposal.
-- 2. A level row must match the accepted proposal it cites: the start level its plan proposal's level, a step the offer
--    (direction, target, and a base equal to the previous level). One proposal makes at most one level, level ids follow
--    each other, an increase is one small step (at most 10 minutes and 1 strength day, the plans.activity constants)
--    at least 14 days after the previous level.
-- 3. Level history and plan items cannot be deleted. `forget_everything` drops these two guards inside its own
--    transaction and puts them back (db/repo.py).
-- 4. A plan proposal can never be the origin of a record in a confirm-gated table.
--
-- A database that already holds two levels citing one proposal cannot take the unique index: the migration then fails
-- and rolls back, leaving the database at version 2.

CREATE TRIGGER trg_plan_items_match_proposal BEFORE INSERT ON plan_items
WHEN NOT EXISTS (
  SELECT 1 FROM plans p JOIN proposals pr ON pr.id=p.origin_proposal_id, json_each(pr.payload_json, '$.items') j
  WHERE p.id=NEW.plan_id AND pr.status IN('accepted','edited')
    AND json_extract(j.value, '$.rule_id')=NEW.rule_id AND json_extract(j.value, '$.text')=NEW.text)
BEGIN SELECT RAISE(ABORT,'plan item does not match the accepted proposal payload'); END;

CREATE TRIGGER trg_plan_items_no_delete BEFORE DELETE ON plan_items
BEGIN SELECT RAISE(ABORT,'plan items cannot be deleted'); END;

CREATE UNIQUE INDEX ux_activity_levels_proposal ON activity_levels(set_by_accepted_proposal);

CREATE TRIGGER trg_activity_levels_sequence BEFORE INSERT ON activity_levels
WHEN NEW.level_id IS NOT (SELECT coalesce(max(level_id)+1, 0) FROM activity_levels)
BEGIN SELECT RAISE(ABORT,'level ids must follow each other'); END;

CREATE TRIGGER trg_activity_levels_match_proposal BEFORE INSERT ON activity_levels
WHEN NOT (
  (NEW.change_kind='start' AND EXISTS (SELECT 1 FROM proposals pr
     WHERE pr.id=NEW.set_by_accepted_proposal AND pr.kind='activity_plan'
       AND json_extract(pr.payload_json, '$.level.minutes')=NEW.minutes
       AND json_extract(pr.payload_json, '$.level.strength_days')=NEW.strength_days))
  OR
  (NEW.change_kind IN('increase','reduce') AND EXISTS (SELECT 1 FROM proposals pr, activity_levels prev
     WHERE pr.id=NEW.set_by_accepted_proposal AND pr.kind='activity_step_offer' AND prev.level_id=NEW.level_id-1
       AND json_extract(pr.payload_json, '$.direction')=NEW.change_kind
       AND json_extract(pr.payload_json, '$.to.minutes')=NEW.minutes
       AND json_extract(pr.payload_json, '$.to.strength_days')=NEW.strength_days
       AND json_extract(pr.payload_json, '$.base.minutes')=prev.minutes
       AND json_extract(pr.payload_json, '$.base.strength_days')=prev.strength_days)))
BEGIN SELECT RAISE(ABORT,'level does not match its accepted proposal'); END;

CREATE TRIGGER trg_activity_levels_step BEFORE INSERT ON activity_levels
WHEN NEW.change_kind='increase' AND NOT EXISTS (SELECT 1 FROM activity_levels p WHERE p.level_id=NEW.level_id-1
   AND NEW.minutes-p.minutes>=0 AND NEW.minutes-p.minutes<=10
   AND NEW.strength_days-p.strength_days>=0 AND NEW.strength_days-p.strength_days<=1
   AND (NEW.minutes>p.minutes OR NEW.strength_days>p.strength_days)
   AND NEW.set_on>=date(p.set_on, '+14 days'))
BEGIN SELECT RAISE(ABORT,'an increase is one small step, at least 14 days after the last level'); END;

CREATE TRIGGER trg_activity_levels_no_delete BEFORE DELETE ON activity_levels
BEGIN SELECT RAISE(ABORT,'level history cannot be deleted'); END;

CREATE TRIGGER trg_conditions_no_plan_origin BEFORE INSERT ON conditions
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_goals_no_plan_origin BEFORE INSERT ON goals
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_issues_no_plan_origin BEFORE INSERT ON issues
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_medications_no_plan_origin BEFORE INSERT ON medications
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_symptom_log_no_plan_origin BEFORE INSERT ON symptom_log
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_diet_log_no_plan_origin BEFORE INSERT ON diet_log
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_diet_notes_no_plan_origin BEFORE INSERT ON diet_notes
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_activity_log_no_plan_origin BEFORE INSERT ON activity_log
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_sleep_log_no_plan_origin BEFORE INSERT ON sleep_log
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_mood_log_no_plan_origin BEFORE INSERT ON mood_log
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_lab_results_no_plan_origin BEFORE INSERT ON lab_results
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_measurements_no_plan_origin BEFORE INSERT ON measurements
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_habits_no_plan_origin BEFORE INSERT ON habits
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_appointments_no_plan_origin BEFORE INSERT ON appointments
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_clinician_questions_no_plan_origin BEFORE INSERT ON clinician_questions
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
CREATE TRIGGER trg_reminders_no_plan_origin BEFORE INSERT ON reminders
WHEN NEW.origin_proposal_id IS NOT NULL AND EXISTS (SELECT 1 FROM proposals WHERE id=NEW.origin_proposal_id AND origin='plan')
BEGIN SELECT RAISE(ABORT,'a plan proposal cannot create a record'); END;
