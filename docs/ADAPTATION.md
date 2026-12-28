# Adaptation and progress views (phase H16)

Code: `src/vitalis/plans/adapt.py` (rules), `plans/progress.py` (views), `services/progress.py` (reads, the one
writer), `web/routes/trends.py` and `web/templates/trends_progress.html` (the Trends additions). No model is called
anywhere in this phase.

## Rules (ADDENDUM-1 section 10, restricted to hold or reduce)

Order matters and is tested: symptoms, then eating-disorder or minor freeze, then stale data, then the signals.

| Step | Input | Result | Records (`plan_adaptations`) |
|---|---|---|---|
| 1 | a symptom entry in the last 14 days (future-dated counts) | the safety red-flag and crisis gate runs on the words first; its fixed cards, then one fixed pause card. Cards only: no note, no offer, the words are never echoed. A gate error still shows the pause card | `frozen` / `symptom_recent` |
| 2 | ED caution active or ED gate matched; possible minor or a blocked activity gate | status `frozen`, fixed sentence per code, no offer | `frozen` / `ed_caution`, `frozen` / `minor_signal` |
| 3 | guideline data past its review date | fixed refusal, no offer | `frozen` / `ruleset_stale` |
| 3b | gate or data could not be loaded | fixed refusal, nothing recorded | none |
| 4 | low energy on 1 or 2 distinct days in 14 | hold note | `hold` / `low_energy` |
| 4 | low energy on 3 or more distinct days in 14 | easing proposal | `reduce_offered` / `low_energy` |
| 4 | 3 or more nights rated 1 or 2 in the last 7 | easing proposal | `reduce_offered` / `poor_sleep` |
| 4 | last week under half of planned sessions done | hold note | `hold` / `missed_sessions` |
| 4 | last week and the week before both under half done | easing proposal | `reduce_offered` / `missed_sessions` |
| 4 | a gate leaves the plan to a clinician | hold note, never an offer | `hold` / `gate` |

An easing proposal lowers weekly minutes by one step (10), never below the entry level (20, or a lower level the
person already has); strength days do not change. With no accepted level, a clinician-first gate, or a plan already at
the entry level, an easing signal becomes a hold. "Exactly half done" is not a miss. Boundaries are in the fixtures.

Never escalate: `ReduceProposal` refuses any step that is not strictly lower in minutes or strength days and higher in
neither. There is no code path in this phase that creates an increase. The thresholds equal those in
`plans/activity.py` (a test pins that), and a grid test checks that this module and the activity builder agree on every
combination of signals.

The reason codes are the existing `ADAPTATION_REASON_CODES`. Fixed copy exists for all 13 codes under each of the three
adaptations (`adapt.history_text`), for example "We held your plan this week because you noted low energy."

## What changes the plan

Nothing here changes a level. `run_adaptation` records reason codes (once per plan, kind and code per UTC day) and
stores the easing step as one open `activity_step_offer` proposal (other open step offers are expired, an identical one
is reused). The level moves only when the person accepts it through `POST /proposals/{id}/accept`, which calls the
existing `services.plans.accept_step` and re-checks gates, flags, symptoms and stale data at accept time. Freezes are
recorded against every active plan; holds and easing offers against the activity plan. With no accepted plan nothing is
recorded.

## Progress views

Counts and simple series only: activity minutes planned (the accepted level in force that week) and logged, nights
logged, energy entries, symptom entry counts (never the words), plan items ticked or skipped and sessions marked done
(from the weekly snapshots written by `record_weekly_snapshots`), the adjustment history in fixed sentences, and lab
results exactly as printed with the printed range (no chart, no arrow, no colour, the printed flag is not carried).

Not shown, by construction and by test: scores, streaks, percentages, ratios, averages, targets, comparisons, weight,
calories, any reading of a lab, and the words in `progress.BANNED` ("on track", "behind", "streak", "score", "goal met",
"diagnos...", shame and judgement words). Every fixed string goes through `safe_text`: a hit shows "Not shown." instead.
Lab cells are the person's own text, shown verbatim and escaped by the template.

The Trends page keeps its existing content and coverage footer; the additions are one included template. Plan parts
(planned minutes, adherence, adjustments) are left out when plan features are off (possible minor, unconfirmed adult).

## Web

- `GET /trends` only reads. It evaluates the rules live and shows hold notes, the fixed cards after a symptom, the
  freeze sentence, or the stale refusal. An easing step shows its sentence; "Accept the smaller week" appears only once
  the proposal exists (after "Save this review").
- `POST /trends/adapt` (CSRF and Origin like every other POST): records the review and stores the proposal.
- Accept uses the unchanged `/proposals/{id}/accept`.

## Verification

 Mutation checks: never-escalate (sign flip, entry floor, both
constructor guards), symptom first (branch off, gate call missing), ED/minor freeze (off, minor dropped), stale refusal,
banned-word lint (lint off, four words dropped from the list, render skips lint).

## Not verified

No real browser. Copy has had no clinician review (it is listed with the other fixed copy that is owed one). The 14/7
day windows and the 3-night and 3-day thresholds are design choices carried over from `plans/activity.py`, not evidence.
The existing Trends series (`queries.trend_series`) still draws a chart for any numeric measurement, including a weight
the person chose to log; this phase did not change it (see STATUS, open items).
