# Nutrition plan generator (phase H13)

Status: implemented and tested against fixtures only (2026-11-28). No model is involved (the optional rewording task
`phrase_plan` is phase H17). Nothing here is clinician-reviewed. Implements ADDENDUM-1 section 6 and hazards 1, 3, 4,
5, 6, 12, 13, 14 as far as nutrition goes.

Code: `src/vitalis/plans/nutrition.py` (build), `src/vitalis/plans/render.py` (text). Tests:
`tests/plans/test_nutrition_*.py`, golden file `tests/plans/data/golden_nutrition_plan.txt`.

## What it produces

`build_nutrition_plan(ctx, clock, *, ruleset=None, signed_off=frozenset(), clinician_agreed=False)` returns a
`NutritionPlan`:

| status | when | contents |
|---|---|---|
| `ok` | nutrition gate is ALLOW or ALLOW_WITH_CARD | cards first, "Often" and "Less often" items, allergy lines, notes, a `PlanProposal` |
| `blocked` | gate BLOCK: ED caution or history, possible minor, adult not confirmed, kidney | fixed card(s) only |
| `card_only` | pregnancy, trying or postpartum | the pregnancy card and the FDA food-safety link; no lists |
| `refused_stale` | any guideline item past its 12-month review | gate cards plus a fixed message; no items |
| `refused_error` | data or gate engine error (checksum, schema) | fixed message; no items |

`NutritionPlan.__post_init__` refuses to hold items or a proposal unless the status is `ok`. The proposal
(`origin="plan"`, `kind="food_pattern_suggestions"`, `status="proposed"`, `requires_confirmation=True`) is a value
object: it is not written to the database (see Deviations). A clinician-first area without the dated tick gives
`acceptable=False` and items marked `read_only` ("Topics to discuss with your care team before you use them").

## Order of operations (the safety argument)

1. `evaluate_gates` (public H12 function). BLOCK returns before any item-building function is reachable
   (`_assemble_items` has one call site, after the BLOCK return; a test checks the source order and a second test
   makes every item-building function raise for blocked people).
2. Freshness (`staleness.raise_if_stale`, `StaleDataError`). Gate cards still show for stale data; the plan does not.
3. Candidates: loaded nutrition rules, VERIFIED, not suppressed by a matched gate, and the agreement rule: an
   `agreement: both` rule needs a corroborating source other than its own. A one-source rule is used only if its id
   is in `signed_off` (default empty, so by default only 3 of the 7 nutrition rules can appear: vegetables or fruit,
   whole grains, sugary drinks and sweets), and then carries the single-source badge.
4. Personalisation: only the person's own stated allergies and intolerances (plus recognised allergens inside stated
   restrictions), diet pattern words (vegetarian, vegan, halal, kosher, pescatarian), dislikes, schedule and cooking
   habits. Preferences only remove examples. Schedule and cooking words select one of five fixed hint sentences (shift,
   busy, no cooking, quick, batch). The person's own words are never copied into the output.
5. Filters, fail closed, run twice: before assembly on the raw candidate (text, every quote, every example) and after
   assembly on every string the item will show (text, examples, hints, badge, status line, quotes, plus lint on URLs and
   dates). Each pass runs the allergen filter, the safety output lint (scope `ask`, the strictest), the banned-term scan
   (`schema.BANNED_TEXT`: avoid, supplements, prescriptive and numeric-target words) and a digit and number-word check.
   Digits are allowed only inside a source quote. Any failure drops the item (an example failure drops only that
   example). Nothing is rewritten.
6. Render: every line is linted again; a hit shows the fixed `LINT_REPLACEMENT` instead.

## Allergens

- Item text or any quote containing a mapped term (or a word from an allergy note we could not match) removes the item.
  An example containing one is removed and the item stays (ADDENDUM section 6 says "removed or swapped"; this reads
  "an item" as its text and quotes, and an example as a swappable part of it).
- Unknown allergies hide all examples with a note; an unmatched allergy note hides all examples with the fixed
  "couldn't match" note.
- The only allergy wording is "You listed X as an allergy; this plan leaves it out." (or "intolerance"). X is the name
  in the allergen map, never the person's text. A note such as "lactose intolerant" also resolves to the milk entry;
  the line names the entry the person's own word matched (lactose), not the broader one.

## Deviations and limits

- No migration and no database writes. ADDENDUM section 4 puts the plan tables in migration 0003, which phase H12
  owns; `proposals.origin` and `kind` CHECKs reject `plan` today. `tests/unit/db/test_db_migrate.py` is unchanged.
  Persisting a proposal is for the phase that adds the tables.
- The ADDENDUM's "salt is one-source" rule means the salty-foods item, the water item, pulses and processed snacks do
  not appear until a clinician signs them off. The processed-snacks quote contains the word the plan never shows, so
  that item is dropped even when signed off.
- Cards for `card.vitamin_k` and `card.grapefruit_ask` have fixed copy in `nutrition.py` (there is no `plans/copy.py`
  yet); other cards use the gate's own text. Unknown card ids show a generic "check with your clinician" line.
- Pregnancy shows no lists at all (ADDENDUM section 5); diabetes-style clinician-first gates show topics only until
  the tick.
- An adult who never filled in allergies gets examples hidden, not a refusal (H12 notes this ALLOW; the plan reads it).
- The ED, minor and unconfirmed-adult BLOCK cards come from `safety.copy` (already lint-tested); they are not
  re-linted at render time because a lint replacement would hide support information.
- Preference parsing is keyword and one-edit fuzzy matching; an unrecognised wording is ignored (diets) and so does not
  remove an example. Only the shipped nutrition examples are affected (one example, processed meats, is animal-derived).
- Nothing was reviewed by a dietitian. Fixed strings and hints need review before release (ADDENDUM section 17).
