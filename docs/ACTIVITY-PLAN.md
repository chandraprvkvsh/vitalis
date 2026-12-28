# Activity and recovery plan generator (phase H14)

Status: implemented and tested against fixtures only (2026-11-28). No model is involved (the optional rewording task
`phrase_plan` is phase H17). Nothing here is clinician-reviewed. Implements ADDENDUM-1 section 7 (exercise and recovery)
and hazards 2, 3, 6, 8, 9, 11, 13 as far as activity goes. It follows the structure of NUTRITION-PLAN.md (phase H13).

Code: `src/vitalis/plans/activity.py` (build, accept), `src/vitalis/plans/render.py` (`render_activity`).
Tests: `tests/plans/test_activity_*.py` (helpers in `tests/plans/activity_helpers.py`), golden file
`tests/plans/data/golden_activity_plan.txt`.

## What it produces

`build_activity_plan(ctx, inputs, clock, *, ruleset=None, clinician_agreed=False)` returns an `ActivityPlan`:

| status | when | contents |
|---|---|---|
| `ok` | activity gate is ALLOW or ALLOW_WITH_CARD, or clinician-first with the dated tick | cards first, stop-rules card, weekly structure, guideline and recovery items, trends, maybe one `StepOffer`, a `PlanProposal` |
| `card_first` | clinician-first gate (heart condition, injury or pain, pregnancy, diabetes, kidney, any other condition) without the tick | cards, stop rules, guideline items marked read-only ("Topics to discuss with your care team before you use them."); no structure, no minutes, no proposal |
| `card_only` | ED caution, event or history | the ED card; no minutes, no days, nothing numeric |
| `blocked` | possible minor, adult not confirmed | fixed card(s) only |
| `ask_first` | pregnancy status never answered (and not stated male) | the pregnancy question card first; no plan |
| `red_flag` | a symptom entry in the last 14 days trips an acute red-flag rule (chest pain, fainting, breathlessness, stroke signs) | the emergency card from `safety.copy`; no plan |
| `refused_stale` | any guideline item past its 12-month review | gate cards plus a fixed message |
| `refused_error` | data or gate engine error, missing or disagreeing ceiling source, or one of the generator's own strings failing its final check | fixed message |

`ActivityPlan.__post_init__` refuses to hold items unless the status is `ok` or `card_first`, refuses a structure,
proposal or offer unless the status is `ok`, and refuses an offer on a frozen plan. The proposal (`origin="plan"`,
`kind="activity_plan"`, `status="proposed"`, `requires_confirmation=True`) is a value object and is not written to the
database (see Deviations).

## Order of operations (the safety argument)

1. `evaluate_gates` (public H12 function; the person's stated injuries are added to `other_text` first so the gate
   engine reads them). BLOCK returns before any builder is reachable; a test makes every builder raise for blocked, ED,
   question-first and red-flag people, and a second test checks the source order.
2. Recent symptom entries (last 14 days, inclusive; entries dated in the future count) are run through
   `safety.redflags.detect`. An acute hit gives the emergency card and no plan. A block card and an emergency card can
   show together. Any other symptom entry, or the context's 7-day symptom or pain counts, freezes progression.
3. ED gives a card only. An unanswered pregnancy question gives the question card first.
4. Freshness (`staleness.raise_if_stale`); gate cards survive stale data, the plan does not.
5. Clinician-first without the tick gives `card_first`.
6. Level, offer, structure, items, trends, proposal; then every generated string is linted, scanned for banned terms,
   checked for judgement words and checked against the numeric whitelist. Any failure gives `refused_error`.

## Level, ceiling, steps

- **Start.** A new plan starts at the person's logged baseline (`ctx.activity_baseline_min_per_week`, median of the
  last three weeks) or the guideline amount, whichever is lower. No logged activity, or a logged baseline of zero,
  starts at the entry level (`ENTRY_MINUTES`, 20: a 10-minute walk on 2 days, ADDENDUM section 7). Strength days start at
  the logged strength days (unknown means none), capped at the guideline days.
- **Ceiling.** Read from the verified quoted lines in `guideline_rules.v1.yaml`: minutes from `act.spread_out`
  ("150 minutes ... each week", CDC adults), strength days from `act.strength` and its corroboration (PAG "2 or more
  days", CDC "at least 2 days"; the two must agree). A missing, unverified or disagreeing source gives `refused_error`;
  the code never falls back to a typed-in number. The ceiling applies to the shown structure, to every offer, and to
  `accept_step`. A state above the ceiling is clamped for display and gets no offers. There is no override path and no
  parameter that could carry one (a test checks the signature).
- **Steps.** One small step at a time (`STEP_MINUTES`, 10 minutes, or one strength day), at most one per 14 days
  (`INTERVAL_DAYS`, counted from the last accepted step, or from the start date for a first step). Minutes go up first;
  a strength day is offered once weekly minutes reach half the ceiling (or the minutes ceiling).
  Step sizes and thresholds are design choices (UNVERIFIED as evidence), as the ADDENDUM says.
- **Offer conditions (all at once).** An accepted state exists; progression is allowed by the gate; no symptom entry
  in 14 days; the two most recent complete weeks both had most planned sessions marked done (more than half) and
  overlap the current level; no low-energy log in 14 days; fewer than 3 poor nights in 7; not at the ceiling.
- **Never automatic.** `build_activity_plan` is pure: it shows the structure for the current state and, separately, an
  offer. `accept_step(state, offer, accepted=True, clock=...)` is the only code that makes a new `PlanState`. It needs a
  literal `True`, the same base state, an offer no more than 7 days old, 14 days since the last step (increase), the
  ceiling (re-read from the data) and a one-step size. `state_from_plan` makes the first state from an acceptable
  `ok` plan only.
- **Adaptation only holds or reduces.** Any low-energy log in 14 days, or a last complete week with under half the
  planned sessions done, holds (no offer; a missed week also adds the "smaller version" note). Three low-energy days in
  14, three poor nights in 7, or two consecutive weeks under half offer an easing step (minutes only, never below the
  entry level, also needs a yes). While frozen, nothing is offered at all.

## Gates and what they do here

| Situation | Result |
|---|---|
| Minor signal, adult not confirmed | `blocked` |
| ED flag, event or history | `card_only`, no numbers |
| Pregnancy status unknown (and not male) | `ask_first` |
| Pregnant, trying, postpartum; heart condition; injury, pain entry, surgery; diabetes or glucose medicines; kidney; any other stated condition | `card_first`; with the tick, `ok` at the baseline level and frozen: the tick unlocks the baseline plan, never progression |
| Any active medicine | the any_rx card first, plan builds, progression stays allowed by that gate |
| Symptom or pain entry in 14 days | frozen, stop rules shown; acute red flags go to `red_flag` |

Deviation from ADDENDUM sections 5 and 13: the gate text for cardiac says "no progression without confirmation", which
could be read as "progression after the tick". Hazard 2 and the phase H14 acceptance line say cardiac and pregnancy
personas get no progression, so the tick never unlocks progression. A clinician-set override path is not built.

## Stop rules and red flags

Every `ok` and `card_first` plan carries `card.stop_rules`. It is built from `safety.copy.emergency_card` over the
verified heart-attack and stroke categories (so the sign lists and links are the ones the safety layer already
shows), plus a heading and the ADDENDUM's pain line ("If pain during or after activity doesn't settle, stop that
activity and check with a clinician."). That pain line and the heading are defined in `activity.py` because
`safety/copy.py` was out of scope for this phase; they are lint-checked like the rest. Red-flag symptoms never produce a
plan, they produce `card.emergency` built by `safety.copy.emergency_card` from the acute hits.

## Recovery

Rest days are part of every week: at most five movement days, so at least two days have nothing planned, and no two
strength days sit back to back (circular, Sunday and Monday count as adjacent). Placement uses only the days the person
says are free. Time of day is the earliest window the person gave (morning before evening) and is left out for shift
workers (a fixed rota line instead). Evening movers also get the wind-down items from `cdc.sleep` (devices off, caffeine
earlier). The recovery items are the `sleep.*` rules `consistent_times` and `regular_exercise` (always) and
`devices_off`, `caffeine_early` (evening movers): guideline text, source, quote and date as for any other item. Rest-day
placement itself is a design choice and the plan says so. No heart-rate zones, weight-loss targets, calorie-burn
numbers or supplements appear anywhere (banned-term scan and lint on every generated string; the schema already bans
them in the data).

## Numbers

Exactly these numeric fields may appear outside a verbatim source quote (`activity.NUMERIC_FIELDS`, pinned by a test):
`structure.minutes_per_week`, `structure.strength_days`, `structure.ceiling_minutes`, `structure.ceiling_strength_days`,
`offer.to_minutes_per_week`, `offer.to_strength_days`, `trend.week_minutes`, `trend.sessions_done`,
`trend.sessions_planned`. The minutes and days come from the baseline or the accepted state, the ceiling from the
guideline quotes; the trend numbers are the person's own logged weeks (no judgement words, no streaks, no "missed").
`numeric_values(plan)` returns the set; tests strip source quotes, urls, ids, checked dates and fixed card copy from
the render and assert every remaining number is in that set.

## Inputs the context does not carry

`PlanContext` has no strength days, equipment, injuries, symptom entries with dates, planned versus done sessions, energy
or sleep-quality days. `ActivityInputs` carries them (all optional; empty is valid and cautious). There is no database
reader yet: building `ActivityInputs` and `WeekLog`s from the tables belongs with the service layer (H7) and the migration
that adds the plan tables, and persisting `PlanState` needs those tables too.

## Tests

| File | What it proves |
|---|---|
| `test_activity_fixtures.py` | 40 profile fixtures (sedentary, shift worker, runner with knee pain, heart condition, pregnant, older adult, minor, ED history, new symptom, red flag, empty profile, and more) with exact expected status, minutes and strength days; invariants on every one; start-low, ceiling-from-data, stale, stop-rules and numeric-whitelist checks |
| `test_activity_gates.py` | BLOCK, ED, question-first and red-flag people never reach a builder; source order; symptom window edges; context flags; injury text never echoed; broken and missing data |
| `test_activity_progression.py` | offers are never applied; 14-day boundary; ceiling; `accept_step` refusals; adherence rules; adaptation only holds or reduces; trends |
| `test_activity_properties.py` | hypothesis: ceiling, start rule, never above the current state, single small steps, symptom freeze, cardiac and pregnancy never progress, purity, rest and strength placement, strings clean, numbers whitelisted, stale never plans |
| `test_activity_mutation.py` | 18 mutants of guards (no-auto-progress, 14-day interval, cap on offer and on state, gate bypass, symptom window and flags, staleness, lint, numeric whitelist, accept-needs-True, red-flag routing, ask-first, adherence, ED switch, low-energy hold, read-only, render lint), each detected |
| `test_activity_golden.py` | golden render (card first, status line, source, quote and date on every item), whitelist equality, proposal shape |

## Deviations and limits

- No migration and no database writes. `proposals.origin` and `kind` reject `plan` today and the plan tables belong to
  the migration that H12 left to a maintainer. A `PlanState` therefore lives with the caller.
- The ED switch follows ADDENDUM section 5 (no minutes, no frequency targets) rather than the task wording "freezes
  progression": ED gives `card_only`.
- The ceiling minutes rest on one verified quote (CDC adults); the PAG executive summary quote that carries the same
  figure is not in the loadable data, so minutes are single-source (strength days are cross-checked).
- Step size, interval, adherence threshold, low-energy and poor-sleep thresholds, chunk size and the five-day maximum
  are design choices, UNVERIFIED as evidence.
- The pain stop line and the stop heading are not in `safety/copy.py` (out of scope) and are defined in `activity.py`.
- Preference parsing is keyword matching on a fixed activity vocabulary; an unrecognised wording is ignored, and a
  clause containing a dislike cue is skipped. The person's own words are never copied into the output.
- Any stale guideline item (activity, sleep or nutrition) refuses the plan, as in H13.
- Nothing was reviewed by an exercise professional or physiotherapist (ADDENDUM section 17).

## H21 changes (2026-11-28)

- Stop rules: a routine plan carries `card.stop_rules` as a calm footer ("Stop and seek advice if any of these
  happen.", `CALM_STOP_TEXT` and `CALM_STOP_LINES`), rendered after the plan. After a logged symptom (14 days) the
  card is the fuller `STOP_CARD_TEXT` with the verified sign lists. Red-flag input still gives `card.emergency` and no
  plan. This replaces the paragraph "Every `ok` and `card_first` plan carries ..." above for the routine case.
- On hold: while a symptom is recent (`symptom_recent`) the plan builds with the frozen note but makes no proposal, so
  `propose_activity` saves nothing and the page has no accept button (P07). A gate hold without a symptom (for
  example the tick path for a heart condition) still proposes its baseline plan.
- Pregnancy: `card_only`, no plan (see GATES.md section 7).
