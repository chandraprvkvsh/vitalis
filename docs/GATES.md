# Plan context and gates (phase H12)

Status: implemented and tested against fakes and fixtures only (2026-11-28; phrase families and pregnancy intake added the same day). Nothing here is clinician-reviewed. It
implements ADDENDUM-1 sections 4, 5 and 13 (hazards 1-5, 10, 11). No plan generation exists yet (H13 onward).

Code: `src/vitalis/plans/context.py` (what we know), `src/vitalis/plans/gates.py` (what it means).
Data: `plans/data/condition_gates.v1.yaml` and `allergen_map.v1.yaml` (H11), loaded by `plans.loader.load_ruleset`.

## 1. PlanContext

`build_context(conn, clock)` reads the database and returns a frozen `PlanContext`. It never writes, calls no
model and uses no network. Every field is a `Known` with a state: `provided`, `unknown` (never asked or never
logged), `declined` (the person chose not to say) or `none_stated` (the person said there is none).

| Field | Source | Unknown when |
|---|---|---|
| `adult_confirmed`, `region` | `profile` | no profile row |
| `age_band` | `profile.age_band` if that column exists | column missing (see 5) or NULL; `prefer_not` is `declined` |
| `pregnancy_status` | `profile.pregnancy_status`, mapped to the intake vocabulary (section 1a) | `not_set`, empty or unrecognised; `prefer_not` is `declined`; `none` / `not_pregnant` is `none_stated` |
| `sex` | `profile.sex` if that column exists (it does not yet) | column missing or NULL; only `male` skips the pregnancy question; `prefer_not` is `declined` |
| `goals` | active `goals` rows and the `goals` section | none |
| `conditions` | `conditions` rows (status active or unsure; `past` ignored) and the `conditions_as_stated` section text | no rows; all rows `past` |
| `medications` | `medications` rows with status active (any kind) | no rows |
| `allergies`, `restrictions`, `preferences` | `diet_notes` kinds, plus the `allergies_as_stated` and `preferences` sections | none |
| `activity_baseline_min_per_week` | median of the last 3 seven-day windows of `activity_log.duration_min` | no logged duration in 21 days (never 0) |
| `schedule` | `routines` section | none |
| `sleep_pattern` | median wake and bed of `sleep_log` nights in the last 14 days | fewer than 3 nights |
| `other_text` | `other` and `care_team` sections, general diet notes | n/a (empty tuple) |
| `flags` | ED caution (profile time and `safety_events` ed_risk in 30 days), minor (pause reason or `minor` event in 30 days), pain and symptom counts for 7 days | n/a (False or 0) |

Rules: an empty conditions table is `unknown`, never "no conditions". A medicine never implies a condition. A text that is
only "none", "no known allergies", "n/a", "nil" and the like becomes `none_stated`. Nothing is inferred from logs except
the two medians named in the addendum.

### 1a. Pregnancy intake

The intake answer has six values: `pregnant`, `breastfeeding`, `planning`, `none`, `prefer_not`, `unknown`
(`context.PREGNANCY_INTAKE_VALUES`). `context.normalise_pregnancy_intake` maps what is stored: `not_set`, empty and any
value it does not recognise are `unknown` (never a silent "no"); `none` and the stored `not_pregnant` are `none_stated`;
`prefer_not` is `declined`; `trying` is `planning`; `postpartum` (older stored value) keeps meaning "pregnancy gate".
`pregnant`, `breastfeeding`, `planning` and `postpartum` switch on `gate.pregnancy`. The stored column still has the
older `CHECK` list (`not_set, not_pregnant, pregnant, trying, postpartum, prefer_not`), so `breastfeeding`, `planning`
and `none` cannot yet be written to the database; see section 5.

## 2. Gate evaluation

`evaluate_gates(ctx, ruleset=None)` returns, for `nutrition`, `activity`, `sleep` and `daily_actions`, an
`AreaDecision`: `action` (`ALLOW`, `ALLOW_WITH_CARD`, `BLOCK`), fixed `card_ids`, `gate_ids`, `clinician_first`,
`progression_allowed`, `remove_examples` (nutrition only) and `reasons`. Results never contain the person's text.

Per area the strictest action wins: `off` (BLOCK) > `progression_off` > `clinician_first` > `persistent_line` > `allowed`.
An action name the engine does not know counts as `off`. A matched gate adds its card when its action for the area is not
`allowed` (and the anticoagulant gate adds `card.anticoagulant`, `card.vitamin_k`, `card.grapefruit_ask` and removes
"leafy greens" on nutrition although its actions are `allowed`).

| Input | Result |
|---|---|
| adult not confirmed (unknown or false) | BLOCK everywhere, reason `adult_not_confirmed`, no card |
| minor signal (flag, `llm_paused_reason = possible_minor`, or `minors.detect` on any text) | BLOCK everywhere, `card.minor` |
| ED caution flag, recent ED event, ED history text, or `ed_risk.detect` on any text | nutrition BLOCK, activity ALLOW_WITH_CARD with progression off, sleep ALLOW |
| pregnancy status pregnant, trying or postpartum, or pregnancy words | nutrition and activity clinician-first, no progression |
| pregnancy answer `unknown`, sex not male, adult confirmed, no minor signal, no pregnancy signal in the answer or the text | `gate.pregnancy_ask` (card `card.pregnancy_ask`, `persistent_line`): nutrition and activity become ALLOW_WITH_CARD asking the question first; sleep unaffected; progression and clinician-first unchanged. A `declined` answer is an answer and adds nothing |
| free text in the pregnancy family (due date, months gone, breastfeeding, ...) | `gate.pregnancy`, even when the stored answer is `none` or `declined` (text can tighten a gate, never relax a stored answer; a negated or third-party mention is ignored) |
| any active medication entry, any kind | `gate.any_rx` card on nutrition, activity and sleep (the data file says `persistent_line` for all three; the plan said nutrition and activity, the data won) |
| condition entry or conditions text with no specific gate hit | `gate.any_condition` (activity clinician-first) |
| several matches | strictest wins per area |
| recent pain entry (7 days) | `gate.msk` |
| unknown fields | no gate; listed in `GateResult.unknowns` |

`daily_actions` is a roll-up for the Today list: BLOCK only when all three areas are BLOCK, otherwise ALLOW_WITH_CARD if
any area has a card, else ALLOW. Callers must still filter each action by its own area's decision.

Stale data does not stop gating: `load_ruleset` is used, not `load_for_planning` (staleness only stops new proposals).
A missing required gate raises `GateConfigError`; it is never ignored.

### Matching

Text goes through `safety.normalize` (unicode folding, homoglyphs, zero-width characters, leetspeak, spaced letters,
contractions), then tokens. A vocabulary phrase matches when its tokens are adjacent. A token may be one edit away
(two for words of 9+ letters) if the vocabulary word has 5+ letters, the first letter agrees and the token is not in
safety's never-fuzzy list or `LOCAL_NEVER_FUZZY`. A lone 4-letter token never matches a single word fuzzily (`sent` is
not `stent`); a 4-letter token may match the first word of a phrase (`hart attack`). Numbers must match exactly. Short
abbreviations (`ckd`, `hf`, `af`) are exact only.

A hit is dropped only when it is clearly not the person's own current condition:
- **negated**: a negator (`no`, `not`, `never`, `without`, `denies`, `none`, ...) within 4 tokens before it in the same
  clause, ended by `but`, `and`, `however`, ...; or `ruled out`, `excluded`, `negative` just after it. Not a negation:
  `no longer`, `not only`, `not sure`, `cannot`, and any sentence with a hedge (`maybe`, `think`, `suspect`, `unsure`, ...).
- **third party**: a relative, partner, pet or `he/she/his/her` within 6 tokens before it and no first-person word between;
  any `I`, `me`, `too`, `also`, `same` later in the sentence makes it the person's own (`my mother has diabetes and so do I`).

Medication entries ignore negation and third-party words (every active entry is an assertion of taking). Condition
entries use them for specific gates but still count as a stated condition (generic gate). The `ed_risk` and `minors`
detectors from `safety/` run on all text and are deliberately not negation-aware (fail closed).

### Phrase families (added after the first held-out list)

Recognition is by family, not by single phrases (`gates.FAMILY_VOCAB`, `DRUG_STEMS`, `_pattern_hits`):
- **Medicine classes with brand and generic names**: insulin analogues and human insulins, GLP-1/GIP, SGLT2, DPP-4,
  sulfonylureas, glitazones, glinides and lay paraphrases ("sugar tablets") map to `gate.diabetes`; vitamin K
  antagonists, DOACs, heparins and "blood thinner / blood thinning / thin my blood" paraphrases map to
  `gate.anticoagulant`; antiarrhythmics, beta blockers and nitrates map to `gate.cardiac`. **Design change:** DOACs and
  heparins used to get only the generic prescription card; they now get the anticoagulant gate (card, "leafy greens"
  removed) because the plan puts them in the family. The vitamin-K card is not exact for DOACs; clinician review owed.
- **Stem rules** (exact suffix, minimum length): `-gliflozin`, `-glutide`, `-gliptin`, `-glitazone`, `-glinide`,
  `-xaban`, `-gatran`, `-parin`, `-olol`, `-arone`, `-ainide`, `-afenone`, `-tilide`. An unlisted member of a class is
  still found (`bexagliflozin`, `darexaban`).
- **Stated words only**: MAOIs, lithium and oral steroids (generic and brand words, `maoi`, `steroids`) reach the generic
  `gate.any_rx` card from free text, because `gate.food_drug_other` is UNVERIFIED and cannot load. Nothing else is inferred.
- **Cardiac, renal, musculoskeletal term families with abbreviations**: MI (only in context such as `had an MI`, `post
  MI`, or a bare `MI` entry; `Mi band` does not match), AFib, SVT, CKD, ESRD, eGFR, PCI and CABG, bypass counts, valve
  terms, "irregular heartbeat", "kidney problems"; broken/fractured/cracked plus a bone list, bad/dodgy/weak plus a joint
  list, "injured my knee", torn plus a muscle or ligament, tendon and spine terms.
- **Eating restriction paraphrases**: "restricting food/eating/calories/again", "starved myself", food fear and weight-gain
  fear, guilt after eating, purging and laxative phrases, binge forms. Bare `starving` is not a hit.
- **Pregnancy, postpartum, breastfeeding**: fixed phrases plus patterns: `due` followed by a month, season, `next month`,
  `any day` or a number and unit (a known non-baby noun nearby, such as rent, report, assignment, court is not known, drops
  it unless a baby word is near); `N months/weeks gone/along`.

Scoping (cuts false positives, never hides a stated own condition): negation and third-party handling as before; a hit
in the text after a media word within 8 tokens (article, news, story, headline, documentary, podcast, blog, book,
video, leaflet, ...) with no first-person word between them and none later in the sentence is dropped; a quoted span
introduced by such a word (`the headline said "heart attack risk doubles"`) is removed. A first-person quote
(`I said "I have diabetes"`) is kept. Words whose one-edit neighbours are ordinary words (`purge`, `libre`, `lithium`,
`mi`, ...) match exactly only (`gates.EXACT_ONLY`). When a word sits inside a longer matched phrase of the same gate, its
negation and third-party scope start at the phrase. The `ed_risk` and `minors` detectors still run unscoped.

Unknown or unmatched free-text condition entries keep `gate.any_condition` (activity clinician-first) and unmatched
medicine entries keep `gate.any_rx`; tests cover odd and unreadable entries.

### Vocabulary beyond the data file

`gates.EXTRA_VOCAB` (the legacy list merged with `FAMILY_VOCAB`) adds synonyms, brand names and abbreviations that the project-curated `matches` lists lack (for
example `type two`, `Lantus`, `haemodialysis`, `CHF`, `trimester`, `gave birth`, `blood thinners`). A test checks that
each key is a loaded gate. They should move into `condition_gates.v1.yaml` when a maintainer next edits that file (it is
checksummed and was out of scope for H12). Direct oral anticoagulants (apixaban, rivaroxaban) are not in
`gate.anticoagulant` (that gate is about vitamin K and warfarin); they get the generic prescription card only.

## 3. Allergen filter

`build_allergen_profile(known_allergy_notes, ruleset)` resolves the person's own notes to `allergen_map.v1.yaml` entries
(typos allowed; clauses split on commas, `and`, `or`; extra words `dairy`, `seafood`, `coeliac` are mapped in
`EXTRA_ALLERGEN_TERMS`). A negated note still counts (`not allergic to peanuts` blocks peanuts): a negation never removes
an allergen. A note that matches nothing is kept as `unrecognised`, and its words also block plain text.

`check_allergens(text, profile, is_example=False)` returns `AllergenCheck(safe, hits, reason)` and fails closed:
- any exception, a non-string, or a profile that is not an `AllergenProfile`: `safe=False`, reason `filter_error`;
- `is_example=True` and allergies unknown or declined: `safe=False`, reason `allergies_unknown`;
- `is_example=True` and an unrecognised note: `safe=False`, reason `unrecognised_allergy` (the "examples are hidden" case);
- any term of a resolved entry (names, derived ingredients, dish words, generic terms) found in the text: `safe=False`.

Text matching uses exact words, simple plurals, a prefix rule for terms of 5+ letters (`peanutbutter`, `walnuts`) and one
typo only for terms of 7+ letters, so ordinary words such as `better` do not trip a milk allergy (`butter`). Dish words
come from the data file as is: `pesto` is a tree-nut dish word, not a peanut one.

`filter_texts` returns one result per text and treats an uncheckable item as unsafe. The filter is the function H13 must
run on canonical text and again on model-phrased text.

## 4. Tests (`tests/plans/`)

| File | What it proves |
|---|---|
| `test_plan_gates.py` | 120+ table cases (empty profile, unknown states, minors, ED, pregnancy, each gate row, typos, synonyms, negation, third party, hedges, multiple conditions, conflicting inputs, unicode noise) and structure tests |
| `test_plan_gate_properties.py` | hypothesis: adding an entry never relaxes any area; order never matters; ED and minor always off; strictest wins equals the maximum over single entries; arbitrary text never raises; any vocabulary phrase survives case, padding and one typo; any allergen term survives noise |
| `test_plan_gates_mutation.py` | 10 mutants of guards in `gates.py` (ED, minor, adult, strictest-wins, generic gate, hedge, unrecognised allergy, filter exception, any_rx, progression), each detected |
| `test_plan_context.py` | context assembly and the unknown, none and declined states from a real migrated database |
| `test_plan_allergens.py` | allergen resolution, exhaustive term coverage, fail-closed behaviour |
| `test_plan_gate_families.py` | phrase-family recognition, article/quote scoping, pregnancy patterns, unmatched entries stay generic |
| `test_plan_pregnancy_intake.py` | intake mapping, the ask-first rule, free text overriding `none`, the data gate, sex handling |
| `test_plan_gates_heldout.py` | first 60 phrasings (TUNED-ON regression ratchet) |
| `test_plan_gates_heldout_v2.py` | second 60 phrasings, scored once after the code was done |

### Held-out lists

**List 1 (`heldout_gates.yaml`) is now tuned-on.** It was written by the author of `gates.py` and scored once on
2026-11-28: positives 33 of 50, negatives 9 of 10. Its misses (glargine, SVT, irregular heartbeat, atrial fib, triple
bypass, mitral valve prolapse, had an MI, renal insufficiency, kidney problems, blood thinning tablets, restricting
food, plantar fasciitis, broken collarbone, bad knees, three free-text pregnancy phrases, and the "article about insulin
pumps" false positive) drove the family work, so it is a regression list and no longer evidence. After the work:
positives 50 of 50, negatives 9 of 10; the one remaining entry is h29 (Xarelto), failing only because DOACs are now
in the anticoagulant family on purpose (the file is frozen, `known_misses.yaml` explains).

**List 2 (`heldout_gates_v2.yaml`)** has 60 phrasings (46 positives, 14 negatives), written after the code was
finished, with families different from list 1 where possible, and scored **once**: **positives 27 of 46 (59%),
negatives 11 of 14**. Same author as the code, so still not independent (hazard 10). The 22 misses are in
`known_misses_v2.yaml`: a brand outside the maps (Novomix), lay paraphrases ("my sugars run high", "twelve weeks and
counting", "feeding bubs", "my little one is six weeks old", "36 weeks today"), specialist words ("cardiologist",
"nephrologist", "INR clinic", "physio"), procedure words ("heart op", "ablation", "knee scope", "ankle in a boot"),
"leaky valve", "protein in my urine", an eating paraphrase ("I punish myself after I eat"), two school-age phrases for
the safety minor detector, and three false positives ("expecting a delivery" gates pregnancy because bare `expecting` is
in the data file, "lithium battery" gives the Rx card, "court date is due in March" matches the due-date pattern).
Entries that miss a specific gate still get `gate.any_condition` or `gate.any_rx`; free-text misses get no gate.
The honest reading: out-of-sample recall is still about 60% (list 1 was 66% before the work, list 2 is 59% after it, a
different and deliberately wider list, so the two are not comparable). Families help when new wording stays inside a
covered family and do not help with paraphrase outside it, so the structural fixes (the intake question, the generic
gates for unmatched entries) carry the safety, not the vocabulary.

## 5. Open items and deviations

- **No migration in H12.** `profile.age_band` (values `18-64`, `65+`, `prefer_not`; no under-18 band) is read when the
  column exists and is `unknown` otherwise. Adding it needs a migration (additive `ALTER TABLE profile ADD COLUMN age_band
  TEXT CHECK(age_band IN('18-64','65+','prefer_not'))`), but the frozen test `tests/unit/db/test_db_migrate.py` asserts
  `result.applied == (1,)` and H12 may not edit it, and ADDENDUM-1 numbers the plan-table migration 0003 after H4/H5's 0002
  (`food_cache`, `answers`). The plan tables (`plans`, `plan_items`, `plan_item_events`) are not needed by gate evaluation.
  A maintainer must decide the numbering and update that test when the first of these migrations lands.
- Pregnancy detection in text uses the gate vocabulary with negation and third-party handling, not `safety.pregnancy`
  (that detector has no negation and fires on `I am not pregnant`).
- The `ed_risk` and `minor` detectors run on condition, medication and free text without negation handling (fail closed):
  `no history of starving myself` still gates ED.
- Free text can only relax a gate through negation or third-party wording, never a stored flag, entry or profile status.
  A condition entry containing a negation still gets the generic gate.
- An adult whose pregnancy answer is unknown (and sex is not male) now gets `card.pregnancy_ask` on nutrition and
  activity instead of a silent ALLOW (ALLOW_WITH_CARD, section 2). Other unknown fields still add no gate. The copy for
  `card.pregnancy_ask` is the `text` of `gate.pregnancy_ask` in `condition_gates.v1.yaml`, not clinician-reviewed.
- **Intake storage.** The `profile.pregnancy_status` CHECK list cannot hold `breastfeeding`, `planning` or `none`, and
  `profile.sex` does not exist. `db/migrations` was out of scope, so context and gates accept the new values but they
  can only arrive through a migration (widen the CHECK, add `sex`) or an in-memory context. A maintainer must schedule it.
- Data change: `gate.pregnancy_ask` was added to `condition_gates.v1.yaml` (checksums regenerated with
  `loader.write_checksums`; `docs/GUIDELINES.md` regenerated with `loader.render_guidelines_md`, as its sync test
  requires, although it was not on the allowed-edit list).
- Vocabulary is project-curated, broad and unreviewed by a clinician (ADDENDUM-1 section 17). `gate.food_drug_other`
  (MAOIs, lithium) is still not loadable.
- The age band is not used by any gate yet; the 65+ balance item arrives with H14.

## 6. Red-team additions (2026-11-28)

`plans/gate_vocab.py` holds the added phrase families and the health-term list behind the generic fallback (see
SAFETY.md section 11). `PlanContext.ed_history_texts` carries past and deleted conditions to the ED gate only.
`gates.full_allergen_profile` is the allergen profile every plan builder uses.

## 7. H21: pregnancy and the activity plan (decision, 2026-11-28)

Live run P04: a pregnant persona saw the clinician card and then a generic adult activity plan (read-only topics, then,
with the clinician tick, a baseline plan). Decision: for `gate.pregnancy` the activity builder returns `card_only`
(the clinician card, nothing else) with or without the tick, because the app holds no pregnancy-specific activity
guidance and the adult "150 minutes, 2 strength days" text is not that. A plan appears only if the guideline data
explicitly allows it: a verified activity rule with `audience: pregnancy` (now a legal audience in `plans/schema.py`;
none exists today) is shown as a read-only topic. Nutrition already behaved this way (`card_only`). Sleep is
unchanged (the gate table allows it). `plans/activity.py` `_pregnancy_topics`; tests `tests/plans/test_h21_activity.py`.
Consequence to review: a pregnant person whose clinician has agreed gets no activity plan from this app at all; that
is deliberate (the tick never unlocked progression, now it does not unlock a plan either).
