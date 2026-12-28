# Sleep suggestions and daily actions (phase H15)

Status: implemented and tested against fixtures and a temporary database only (2026-11-28). No model is involved (the
optional rewording task `phrase_plan` is phase H17). Nothing here is clinician-reviewed. Implements ADDENDUM-1 sections 8
and 9, and the adaptation rows of section 10 that concern the daily list.

Code: `src/vitalis/plans/sleep.py` (sleep build and log reader), `plans/daily.py` (daily view and adaptation),
`plans/render_daily.py` (text for both). Tests: `tests/plans/test_sleep_*.py`, `tests/plans/test_daily_*.py`, helpers
`sleep_helpers.py` and `daily_helpers.py`, golden files `tests/plans/data/golden_sleep_*.txt` and `golden_daily_*.txt`.

## Sleep suggestions

`build_sleep_plan(ctx, nights, clock, *, ruleset=None)` returns a `SleepPlan`; `load_sleep_nights(conn, clock)` reads the
logged nights (read-only, last 28 days, deleted rows ignored).

| status | when | contents |
|---|---|---|
| `ok` | the sleep gate is ALLOW or ALLOW_WITH_CARD | cards (provider card first), items, notes, a `PlanProposal` of kind `sleep_suggestions` |
| `blocked` | possible minor, unconfirmed adult | fixed card(s) only; never the provider card |
| `refused_stale` | a guideline item is past its 12-month review | gate cards, the provider card if it applies, a fixed message; no items |
| `refused_error` | data or gate engine error | fixed message; no items |

Items come only from the loaded `area: sleep` guideline rules (`cdc.sleep`, `aasm.2015`): consistent times, bedroom,
devices off, meals and alcohol, caffeine earlier in the day (in words, never a clock time), regular exercise, and the
duration line (information, not a target). `sleep.talk_to_provider` is a signpost, never an item. There is no habit in
the data for a "wind-down window", so none is written; the closest items are devices off and the bedroom.

Personalisation (wording "Your log shows ..."; every number computed by code):

| item | line (needs 3 or more logged nights unless noted) |
|---|---|
| consistent times | "Your log shows N logged nights recently, and you usually get up around HH:MM." and "Your logged bedtimes run from HH:MM to HH:MM." |
| devices off | "With a usual bedtime around HH:MM, the public line is devices off at least M minutes before." (M is read from the quoted CDC line) |
| meals and alcohol | "Your log shows a usual bedtime around HH:MM." |
| regular exercise | "Your log shows about N minutes of activity in a typical week." (from the activity baseline; no log means no line) |

The usual times are medians of the person's own logged values (the 14 most recent nights). No new target time is ever
written. A person who sleeps in the daytime (more than half of at least three logged bedtimes between 05:00 and 17:00)
or whose schedule note mentions shift or rota words gets only the consistency and duration items plus a fixed note.
ED caution drops the exercise item (the data file's `suppressed_by`). Pregnancy leaves sleep unchanged (the gate allows
it). Any active medicine adds the generic prescription card.

### Provider card (named constants in `sleep.py`)

`POOR_QUALITY_MAX = 2`, `ESCALATION_WINDOW_NIGHTS = 14`, `ESCALATION_POOR_NIGHTS = 10`. When 10 or more of the 14 most
recent logged nights (fewer if fewer are logged) have a rating of 2 or lower, or any note in the last 28 days contains
snoring, gasping, choking or stopping-breathing words, the plan shows one fixed card: "Talk to your healthcare provider
if you regularly have problems sleeping." with the CDC link, a clinician question, and (for the count trigger only) a
count line "Your log shows 10 of your last 14 logged nights with a low sleep rating that you gave." The words trigger
shows the same card without a count line. No sentence names a possible cause, and the person's words are never repeated
(a test checks that apnoea, snoring and breathing words never appear in anything shown).

## Daily actions

`build_daily_view(ctx, clock, inputs, *, local_date=None, ruleset=None, clinician_agreed=frozenset())` returns a
`DailyView`. `DailyInputs` carries what the future storage layer will supply: accepted items (`AcceptedItem(rule_id,
area)`), `ActionEvent`s (done, tiny_done, skipped, note), `EnergyEntry`s (the person's own 1-5 rating),
`logged_today` and `new_symptom_entries`.

| status | when | contents |
|---|---|---|
| `ok` | gates leave something open | up to 3 actions, cards, notes, an optional "You logged on N days this week." line |
| `paused_symptom` | any non-blank new symptom entry | the safety gate's fixed cards (emergency, crisis), then one fixed pause card |
| `blocked` | possible minor, unconfirmed adult | fixed card(s) only |
| `refused_error` | data or gate error | fixed message |

The symptom check runs first and regardless of the plan gates. The pause card says only that the list is paused and that
the person can add the entry to clinician questions; it repeats nothing and interprets nothing. A gate error fails closed.

An action is `DailyAction(area, rule_id, text, source_id, source_url, kind, events, stale_note)`. Plan items are
re-resolved from the guideline data by rule id, so stored text is never trusted. They must be a VERIFIED `action` rule of
the stated area; the area must not be BLOCK; a clinician-first area needs the person's tick for that area; the rule must
not be suppressed by a matched gate; nutrition text must pass the allergen filter (allergies and stated restrictions); the
text must pass lint, banned terms and the no-digits rule. Nutrition items read "Often: ..." or "Less often: ...". Items
from stale data stay visible with a fixed note. Two fixed logging prompts (sleep, activity; source id
`app.logging_prompt`) fill spare room; they disappear once that log exists today, and there is no activity prompt for a
person with ED caution. Events are `done`, `tiny_done`, `skipped`; there is no score, rank, streak or priority field.

Selection: one item from each area in turn, the starting area and the item inside an area moving with the date, then
prompts, then the cap cuts the list. The cap is `MAX_DAILY_ITEMS = 3`.

### Adaptation (only ever fewer items)

| signal (counted by code) | effect |
|---|---|
| a low-energy entry (2 or lower) today | cap 1 |
| 2 or more low-energy days in the last 7 | cap down by 1 |
| 2 or more skipped actions in the last 7 days | cap down by 1 |
| 3 or more days without any logged action in the last 7, counted from the first logged action | cap down by 1 |

The cap never goes below 1 and never above 3. A person with no history is not treated as quiet. When the cap is reduced a
fixed note says the list is lighter and that anything may be skipped. Copy never says "missed", "streak" or "behind"
(tests scan for these).

## Tests

| file | what it proves |
|---|---|
| `test_sleep_fixtures.py` | 35 exact cases: counts, thresholds (9, 10, 14 of 14), window and ordering, words trigger without echo, shift, minor, ED, pregnancy, medicine, stale, ignored nights, proposal shape |
| `test_sleep_load.py` | the database reader: read-only, deleted and old rows ignored, bad values become None |
| `test_sleep_properties.py` | hypothesis: numeric whitelist, escalation equals an independent count, lint and banned words, minor never gets items, determinism, notes never echoed |
| `test_sleep_strings.py` | fixed strings pass lint and the banned scan; two golden files; render lints every line |
| `test_sleep_mutation.py` | 10 guard mutants (gate bypass, threshold, poor definition, stale, digit, banned terms, ED suppression, shift, number whitelist, render lint), each caught |
| `test_daily_fixtures.py` | 38 exact cases: areas, rotation, sources, gates, tick, allergen, unknown ids, adaptation, progress line, copy words, invariants |
| `test_daily_symptoms.py` | symptom first: emergency and crisis cards, benign pause, gate failure fails closed, no interpretation |
| `test_daily_properties.py` | hypothesis: at most 3, adding low energy never raises the cap, gated areas never appear, a symptom always empties the list, numbers only from inputs |
| `test_daily_strings.py` | fixed strings; golden files for a normal, a low-energy and a symptom day |
| `test_daily_mutation.py` | 10 guard mutants, each caught |
| `test_daily_e2e.py` | real migrated database, real nutrition and sleep plans accepted, 30 simulated days: never more than 3, one item on low-energy days, a symptom empties only that day |

## Deviations and limits

- No persistence. The plan tables (`plans`, `plan_items`, `plan_item_events`) do not exist yet (migration 0003 is the
  a maintainer's call, see GATES.md). `AcceptedItem`, `ActionEvent` and `EnergyEntry` are the values the storage layer must fill.
  There is no energy log table; "low energy" is an input, not something read from the database here.
- Soft reminders, quiet hours and the Momentum nudge budget (the H15 line in ADDENDUM section 16) are not built:
  they need the H6 daemon and are out of scope for this module. Nothing in this module sends anything.
- Only accepted items that are rules in `guideline_rules.v1.yaml` can appear. Exercise-ladder steps (H14) have no
  resolver here yet; the activity module's items need one before the daily list can show them.
- The words trigger fires on "no snoring" too (negation is not handled; the card is a signpost and failing toward it is
  the safe direction). Snoring and breathing words are matched with a small word list, not a classifier.
- Shift detection is by logged bedtime or schedule words only; an unrecognised wording gets the full item set.
- Quotes keep the word "avoid" (CDC wording); our own text never uses it (the banned-term scan skips only that word, and
  only for quotes).
- All fixed strings, thresholds (10 of 14, rating 2 or lower, the cap rules) and the personal-line wording need clinician
  review before release (ADDENDUM section 17, item 4).
