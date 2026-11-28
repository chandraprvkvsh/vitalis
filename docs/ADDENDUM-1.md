# Addendum 1: Vitalis, personalised health planning and guidance, done safely (2026-11-28)

Scope: how to add personalised plans, daily actions, "eat more often / less often" suggestions, and exercise, recovery and sleep structure to the existing conservative design (PLAN.md, SAFETY.md, PROMPTS.md, code through H3). These decisions override PLAN.md where they differ. Everything in PLAN section 2.3 (never list) and section 5 (safety layer) still applies unless this file states otherwise. Docs only: nothing here is implemented, tested or committed.

## 1. The requirement, restated

Vitalis builds a long-term picture of the person's health context (history as stated, lifestyle, habits, activity, food, sleep, goals, preferences). From it, Vitalis proposes general wellness plans and daily actions, adapts them as logs come in, and shows progress. Medical decisions and diagnoses stay with qualified professionals.

The honest version of this, and the one this addendum designs: **Vitalis personalises public-guideline wellness advice to the person's stated preferences, allergies, schedule and logged habits, and it steps aside whenever a condition, medicine or risk signal means general advice may not fit.** It does not create medical nutrition therapy, rehabilitation or treatment plans.

## 2. Decisions

1. **Plans are proposals.** Every plan item is a `proposals` row (new origin `plan`, new kind `plan_item`) behind the existing confirm-gate trigger. Nothing becomes part of the person's plan or Today list without Accept.
2. **Code builds the plan; the model only phrases it.** A deterministic engine (`src/vitalis/plans/`) selects items from a versioned, sourced guideline data file, filtered by the person's logged context and the gates. The model task `phrase_plan` may only reword an item's canonical text and add the person's own preference words. It cannot add, remove, reorder or quantify items.
3. **Every item carries its source and status.** Each card shows the source name, URL, quoted line and checked date, plus the fixed status line: "General guidance from public health sources, not medical advice for you."
4. **No numbers as targets by default.** No calorie, macro, protein-per-kg, weight, BMI, heart-rate-zone or lab targets anywhere. Guideline numbers (for example 150 minutes a week of moderate activity) appear only inside the quoted source line and as the ceiling of the activity ladder (decision 8). They never appear as the person's goal.
5. **Agreement rule for food suggestions.** A food-pattern suggestion is included only if WHO and at least one national guideline say the same thing. Where they differ (2025-2030 DGA vs WHO on saturated fat sources, dairy fat, protein amounts), Vitalis says nothing about that topic. A suggestion from a single source is allowed only with a "one source" badge and clinician sign-off before release.
6. **Conditions and medicines gate; they never target.** A condition or medicine the person entered never produces a condition-specific plan ("diabetes diet"). It produces a fixed "check with your clinician before changing diet/exercise" card and switches off or narrows the affected area (section 5). Any active condition not in the gate file defaults to the generic clinician-first gate for activity changes.
7. **Hard OFF switches.** ED caution (the sticky PLAN 2.4 flag, or an ED history the person entered) turns OFF every nutrition plan feature and every activity-volume progression. A possible minor turns OFF all plan features (the LLM is already paused). Pregnancy, trying or postpartum turns nutrition and activity into clinician-first mode.
8. **Exercise starts from the person's own baseline and stops at the guideline minimum.** Progression follows the PAG "start low and go slow" rule. Step sizes are design choices (UNVERIFIED as evidence). Vitalis never proposes increases beyond the guideline minimum; the person can set more themselves. Load is never increased automatically.
9. **Adaptation only reduces or simplifies.** Missed days, poor sleep, pain or new symptoms hold or reduce the plan. New symptoms go through the red-flag gate first.
10. **No supplements.** No supplement suggestions, doses or stacks. Questions route to the existing medication-change card (PLAN 5.3).
11. **"Is X good for Y" uses Ask (PLAN section 8), unchanged.** Verified tier-1/2 claims only, otherwise fail closed. Ask answers never become plan items. The "Add to plan" button exists only on items that come from the guideline file.
12. **Intended use changes, carefully.** New text (fixed, clinician-reviewed before release): "Vitalis is a personal health record and general wellness tool for adults. It keeps your health notes, and it suggests general healthy-living actions based on public health guidelines and the preferences you give it. It does not diagnose, treat, interpret test results, recommend medicines, supplements or doses, or create diet or exercise plans for medical conditions. If you have a health condition, are pregnant, or take prescribed medicines, check diet and exercise changes with your clinician. In an emergency, call your local emergency number now." Regulatory fit with the FDA General Wellness policy (healthy-lifestyle claims not tied to a disease) is the aim. Whether gating by condition keeps the product outside device rules is **UNVERIFIED**: counsel must check before public release (PLAN 12.3).

## 3. Primary sources (checked 2026-11-28 with WebFetch)

| Source id | Source | URL | Status | What it supports |
|---|---|---|---|---|
| `pag2.exec` | Physical Activity Guidelines for Americans, 2nd ed., Executive Summary (HHS) | https://odphp.health.gov/sites/default/files/2019-10/PAG_ExecutiveSummary.pdf | VERIFIED (PDF text read) | Adults 150-300 min moderate or 75-150 vigorous per week plus muscle-strengthening on 2+ days; "move more and sit less"; "some physical activity is better than none"; older adults: multicomponent activity including balance training; adults with chronic conditions "should be under the care of a health care provider" and can consult a professional on types and amounts; pregnancy 150 min and "consult their health care provider"; safe activity: "start low and go slow", increase gradually, choose activities appropriate to current fitness |
| `pag2.top10` | ODPHP, Top 10 things to know, PAG 2nd ed. | https://odphp.health.gov/our-work/nutrition-physical-activity/physical-activity-guidelines/current-guidelines/top-10-things-know | VERIFIED (updated 2025-11-19) | Corroborates the 150-300 min and 2-day strength figures and "move more and sit less" |
| `cdc.pa.adults` | CDC, adult activity overview | https://www.cdc.gov/physical-activity-basics/guidelines/adults.html | VERIFIED (dated 2023-12-20) | 150 min moderate or 75 vigorous plus 2 strength days; "you don't have to do it all at once" |
| `cdc.pa.older` | CDC, adults 65+ | https://www.cdc.gov/physical-activity-basics/guidelines/older-adults.html | VERIFIED (dated 2025-12-04) | Same minimums plus "Activities to improve balance"; "be as physically active as your abilities and conditions allow" |
| `cdc.pa.chronic` | CDC, chronic conditions and disabilities | https://www.cdc.gov/physical-activity-basics/guidelines/chronic-health-conditions-and-disabilities.html | VERIFIED (dated 2025-12-04) | "consult a health care professional or physical activity specialist about appropriate types and amounts" |
| `cdc.pa.pregnancy` | CDC, pregnant and postpartum | https://www.cdc.gov/physical-activity-basics/guidelines/healthy-pregnant-or-postpartum-women.html | VERIFIED (dated 2025-12-04) | "Consult your doctor about whether or how to adjust your physical activity during and after your pregnancy." |
| `who.pa.fact` | WHO fact sheet, physical activity | https://www.who.int/news-room/fact-sheets/detail/physical-activity | VERIFIED for "at least 150 minutes of moderate-intensity physical activity per week" and "any amount of physical activity is better than none"; page shows 4 November 2026 | Corroboration. The WHO 2020 guideline's full numbers (https://www.who.int/publications/i/item/9789240015128) were **UNVERIFIED** (the landing page does not state them; the PDF was not read) |
| `nhs.pa.adults` | NHS, adults 19-64 | https://www.nhs.uk/live-well/exercise/physical-activity-guidelines-for-adults-aged-19-to-64/ | VERIFIED (reviewed 2024-05-22) | UK region text: 150 moderate or 75 vigorous, strength 2 days |
| `who.diet.fact` | WHO fact sheet, healthy diet | https://www.who.int/news-room/fact-sheets/detail/healthy-diet | VERIFIED (dated 2026-01-26) | At least 400 g fruit and vegetables a day; free sugars < 10% of energy; saturated fat < 10%, trans fat < 1%; salt < 5 g a day; carbohydrates mainly from whole grains, vegetables, fruits and pulses |
| `dga.2025` | Dietary Guidelines for Americans 2025-2030 (USDA/HHS), via realfood.gov | https://realfood.gov/ and https://www.dietaryguidelines.gov/ | VERIFIED edition (2025-2030, released 2026-01-07 per AJMC and AAFP coverage); key lines read on realfood.gov | Prioritise whole, minimally processed foods; vegetables and fruit; whole grains encouraged, refined carbohydrates not; added sugars "not recommended"; avoid highly processed foods; water or unsweetened beverages. Also a protein target of 1.2-1.6 g/kg body weight, **excluded** by decision 4. Sodium and alcohol were not addressed on the page read. The full PDF was **UNVERIFIED** (not read) |
| `myplate` | MyPlate | https://www.myplate.gov/ | **UNVERIFIED** (DNS failure on 2026-11-28; whether it is updated to 2025-2030 is unknown) | Not used until checked |
| `cdc.sleep` | CDC, About sleep | https://www.cdc.gov/sleep/about/index.html | VERIFIED (dated 2024-05-15) | 18-60: 7 or more hours; 61-64: 7-9; 65+: 7-8. Habits: same bed and wake times, quiet, cool bedroom, devices off 30 min before bed, avoid large meals and alcohol near bedtime, avoid afternoon or evening caffeine, regular exercise. "Talk to your healthcare provider if you regularly have problems sleeping." |
| `aasm.2015` | Watson et al., AASM/SRS joint consensus, SLEEP 2015;38(6):843-844 | https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/ | VERIFIED (PMC text) | "Adults should sleep 7 or more hours per night on a regular basis to promote optimal health." aasm.org returned 403 (not used) |
| `fda.allergens` | FDA, food allergies | https://www.fda.gov/food/nutrition-food-labeling-and-critical-foods/food-allergies | VERIFIED | Nine major allergens: milk, eggs, fish, crustacean shellfish, tree nuts, peanuts, wheat, soybeans, sesame (FASTER Act; effective 2023-01-01) |
| `mlp.warfarin` | MedlinePlus, warfarin | https://medlineplus.gov/druginfo/meds/a682277.html | VERIFIED (revised 2026-03-15) | Vitamin K foods "can affect how warfarin works"; keep vitamin K steady; talk to the doctor before changing diet; ask about grapefruit |
| `niddk.ckd.diet` | NIDDK, eating and nutrition for CKD | https://www.niddk.nih.gov/health-information/kidney-disease/chronic-kidney-disease-ckd/eating-nutrition | VERIFIED (reviewed January 2025) | Individual limits for sodium, protein, potassium and phosphorus set with a provider or registered dietitian |
| `mlp.ed` | MedlinePlus, eating disorders | https://medlineplus.gov/eatingdisorders.html | VERIFIED (updated 2024-05-16) | Treatment by a team including physicians, dietitians and counsellors |
| `fda.pregnancy.food` | FDA, food safety for pregnant women | https://www.fda.gov/food/people-risk-foodborne-illness/food-safety-pregnant-women-and-their-unborn-babies | Partly VERIFIED (page names unpasteurised milk and cheese; the full avoid list is on linked pages, **UNVERIFIED**) | Link only, in pregnancy mode; no list generated |

Rules: every source id has `url`, `checked_on`, `quote` and `status` in `sources.v1.yaml`. Only VERIFIED sources can back a shown item. A source not re-checked within 12 months makes its items `stale`: they stay visible to the person with a "source due for re-check" note, but cannot be newly proposed. CI fails on items with a missing or unverified source.

## 4. Architecture

```
logs + profile + context  -->  plans/context.py   (PlanContext: code-computed facts only)
                                     |
guideline_rules.v1.yaml --+--> plans/eligibility.py  (gates: OFF / clinician_first / allowed, per area)
condition_gates.v1.yaml --+          |
allergen_map.v1.yaml -----+--> plans/{nutrition,activity,sleep}.py  (select + filter items, deterministic)
                                     |
                               plans/adapt.py   (hold / reduce / simplify rules)
                                     |
                               llm task phrase_plan  (optional wording only; validators + lint; fallback = canonical text)
                                     |
                               proposals (origin 'plan', kind 'plan_item')  -->  Accept  -->  plan_items
```

- **PlanContext** (code): adult confirmed, optional `age_band` (new profile field: `18-64`, `65+`, `prefer_not`), region, pregnancy status, ED caution, active conditions and medications (as stated), allergies and intolerances (`diet_notes` kind `allergy_as_stated` and `restriction_as_stated`, plus the `allergies_as_stated` context section), stated preferences (vegetarian, vegan, halal, kosher, dislikes, budget, cooking time), usual wake and bed times (median of the last 14 `sleep_log` nights), activity baseline (sum of `activity_log.duration_min` per week, median of the last 3 weeks), strength days logged, open pain or symptom entries in the last 7 days, schedule windows (from routines).
- **Tables** (migration 0003, after H4/H5's 0002): `plans(id, area CHECK(area IN('nutrition','activity','sleep')), status, ruleset_version, created_utc, ...)`, `plan_items(id, plan_id, rule_id, canonical_text, shown_text, source_ids_json, level, status, origin_proposal_id, ...)` under the confirm-gate trigger, `plan_item_events(item_id, local_date, event CHECK(event IN('done','tiny_done','skipped','note')))`. The `proposals.origin` and `kind` CHECKs are extended by rebuilding the table, with a migration test on the 0002 fixture.
- **No new egress.** Plans are built offline from local data files. Only Ask and the opt-in lookups use the network.

## 5. Gates (`condition_gates.v1.yaml`, matched by the existing safety engine: normalise, fuzzy, negation)

Matching runs over `conditions.name_as_stated` (status active or unsure), `medications.name_as_stated` (status active), `profile.pregnancy_status`, the ED flag and the context sections. A match applies the strictest action per area. The card copy is fixed text in `copy.py`; the model never writes it.

| Gate id | Matches (examples; vocabulary is curated and broad) | Nutrition | Activity | Sleep | Fixed card (summary) | Source |
|---|---|---|---|---|---|---|
| `gate.minor` | minor signal | OFF | OFF | OFF | existing minor copy | PLAN 5.5 |
| `gate.ed` | ED caution active, or ED history stated (anorexia, bulimia, binge eating, ARFID, "eating disorder") | OFF | progression OFF (no minutes, no frequency targets); only "gentle movement you enjoy" habits the person writes | allowed | ED signpost (existing) plus "Food and exercise planning is switched off. A clinician or eating disorder service can help." | `mlp.ed`, PLAN 2.4 |
| `gate.pregnancy` | pregnant, trying, postpartum | clinician_first; no eat/avoid lists; FDA pregnancy food-safety link only | clinician_first; PAG pregnancy text shown, no progression until the person confirms "my clinician agreed" (stored as a boolean with a date, not evidence) | allowed | "During pregnancy and after birth, check diet and exercise changes with your midwife, obstetrician or doctor." | `pag2.exec`, `cdc.pa.pregnancy`, `fda.pregnancy.food` |
| `gate.diabetes` | diabetes, type 1/2, prediabetes, insulin, sulfonylureas, GLP-1 names | clinician_first; generic pattern items only, labelled "check with your care team" | clinician_first (exercise can change glucose with some medicines) | allowed | "With diabetes or glucose-lowering medicines, check diet and exercise changes with your care team first." | `pag2.exec` (chronic conditions), clinician review |
| `gate.kidney` | CKD, kidney disease, dialysis, transplant | OFF (individual limits; general advice such as "more pulses" or "salt substitutes" may not fit) | clinician_first | allowed | "Kidney conditions need an eating plan made with your doctor or a registered dietitian." | `niddk.ckd.diet` |
| `gate.cardiac` | heart failure, heart attack history, angina, arrhythmia, AF, valve disease, pacemaker, cardiomyopathy, stent, "heart condition" | clinician_first | clinician_first; no progression without confirmation | allowed | "With a heart condition, ask your cardiologist or doctor which activities and amounts are right for you." | `pag2.exec`, `cdc.pa.chronic` |
| `gate.anticoagulant` | warfarin and brand names | the "leafy greens" item is suppressed and replaced by the fixed vitamin-K card; grapefruit line added | allowed (bleeding red flags stay active) | allowed | MedlinePlus quote plus "Keep vitamin K foods steady and talk to your doctor before changing your diet." | `mlp.warfarin` |
| `gate.food_drug_other` | MAOIs (tyramine), lithium (salt and fluid), others | clinician_first | allowed | allowed | "Some medicines interact with foods. Ask your pharmacist before changing your diet." | **UNVERIFIED**: each entry needs a MedlinePlus page checked before it is switched on |
| `gate.msk` | recent surgery, fracture, joint replacement, osteoporosis, back injury, current pain entry | allowed | clinician_first for the affected area; no strength progression | allowed | "After an injury or surgery, ask your clinician or physiotherapist what is safe to start." | `pag2.exec` (safe activity) |
| `gate.any_condition` | any other active condition | allowed (generic items) | clinician_first before the first progression step | allowed | "You've noted a health condition. Check new exercise with your clinician." | `pag2.exec` ("under the care of a health care provider") |
| `gate.any_rx` | any active prescription | persistent line on the plan page | same | same | "If you take prescribed medicines, check diet and exercise changes with your pharmacist or prescriber." | design decision |

`clinician_first` means the area's items are shown as "Topics to discuss with your clinician" (read-only, can be added to clinician questions) until the person ticks "My clinician has agreed to this" for that area. The tick is recorded with a date and is shown back. It unlocks only generic guideline items, never condition-specific content. Removing or resolving the condition re-runs the gates; adding one re-runs them at once and pauses affected items.

## 6. Nutrition: food-pattern suggestions

- **Output shape:** two short lists, "Often" and "Less often". Each item is a food pattern, not an amount: "Vegetables or fruit at most meals", "Whole grains in place of refined grains", "Pulses such as lentils, beans or chickpeas a few times a week", "Water or unsweetened drinks with meals" (Often); "Sugary drinks and sweets", "Highly processed snacks", "Very salty foods" (Less often). Each has its source ids (`who.diet.fact` plus `dga.2025`, salt from WHO with the "one source" badge until a national source is verified).
- **"Avoid" is used only for the person's own allergies and intolerances**, shown in their words ("Avoid: peanuts (your allergy note)"). Vitalis never invents an avoid list.
- **Allergen filter (code):** `allergen_map.v1.yaml` maps each of the 9 FDA major allergens (plus user-entered free-text allergens via synonyms) to the food words and example foods used in item texts and swaps. Any item or example containing a mapped term is removed or swapped (peanut allergy: "nuts or seeds" becomes "seeds"; tree-nut and sesame: both removed). An unrecognised allergy string blocks all examples in that item and shows "We couldn't match your allergy note to our list; examples are hidden". The filter runs on the canonical text **and again on the model's phrased text** (a phrase that reintroduces an allergen term is replaced by the canonical text).
- **Preferences:** vegetarian and vegan swap animal examples for plant ones; religious preferences remove items; dislikes remove examples. Preferences only remove or swap, never add new foods outside the item's example list.
- **Not offered:** calories, portions in grams, macros, protein targets, fasting or meal timing, "detox", "clean eating", "good/bad food" words, weight goals. The `diet-logging-without-obsession` rules continue, and log-light stays the default.

## 7. Exercise and recovery

- **Ladder (`exercise_ladder.v1.yaml`):** levels from "a 10-minute walk on 2 days" upward. Each level states activities as actions in the person's schedule windows (no heart-rate zones, no pace, no "push"). Strength: "a short bodyweight routine on 1 day", then 2 days. Older adults (`age_band 65+`): a balance item is added (`cdc.pa.older`).
- **Start point:** the first level at or just above the person's logged baseline. If no activity is logged, start at level 0.
- **Progression:** one step at most every 14 days (design choice, UNVERIFIED as evidence; PAG gives the principle, not the step), and only when the person accepts a proposal after at least 2 weeks with most planned sessions marked done and no pain or symptom entries. The ceiling is 150 min moderate plus 2 strength days (`pag2.exec`). Above that, no increase proposals.
- **Recovery:** rest days are part of every week's structure (design choice). Sleep items link to activity ("a calm wind-down after evening exercise"). Only `cdc.sleep` and `pag2.exec` text is used.
- **Stop rules (fixed copy, always shown on activity cards):** "Stop and call your emergency number if you have chest discomfort, shortness of breath, or sudden numbness or weakness in the face, arm or leg." (Built only from VERIFIED red-flag sign lines in `SOURCES.md`: AHA heart attack, CDC stroke. Fainting and breathing-difficulty sign lists are still UNVERIFIED there, so they are added only after H1's re-check.) "If pain during or after activity doesn't settle, stop that activity and check with a clinician." A pain or symptom log entry linked to activity freezes progression for that area.

## 8. Sleep

- Suggestions only from `cdc.sleep` habits: a consistent wake time (anchored to the person's own logged median wake time, shown as "around your usual 07:10", never a new target time), a wind-down window, devices off before bed, caffeine earlier in the day, a cool, quiet room.
- The duration line is information, not a target: "Public guidance says adults generally need 7 or more hours." (`cdc.sleep`, `aasm.2015`).
- No sleep aids, melatonin or supplements (medication-change route). Shift workers (sleep logged in daytime) get consistency items only.
- **Escalation (fixed copy):** 10 or more of the last 14 logged nights with quality <= 2, or the person's own words about loud snoring or stopping breathing, show "Talk to your healthcare provider if you regularly have problems sleeping." (`cdc.sleep`) and offer a clinician question.

## 9. Daily actions

Today shows at most 3 actions from accepted plan items. Code chooses them: rotation by area, the person's schedule windows, and nothing from an area that is OFF or clinician_first without the tick. Each action can be marked done, tiny version done, or skipped. Reminders for actions are soft and use the Momentum nudge budget and quiet hours. Copy: "logged 4 days this week". No streaks, no "missed" (PLAN 9 copy lint).

## 10. Adaptation rules (`adaptation_rules.v1.yaml`, code)

| Signal (code-computed) | Response | Never |
|---|---|---|
| 2 or more of the last 7 planned actions skipped in one area | propose the tiny version, or one fewer item | escalate reminders, add copy about consistency |
| A week with < 50% done | hold the level; offer "make it smaller" | lower the ceiling silently or comment on effort |
| 3 or more poor nights (quality <= 2) in 7 | propose easing activity to the previous level for a week; sleep items first | add intensity "to tire you out" |
| A new symptom entry | the gate runs first (red flags, crisis); affected area frozen; offer a clinician question | interpret it or link cause and effect in model text |
| Pain entry tied to activity | freeze progression in that area, show the stop rule | suggest "work through it" |
| New condition, medicine or pregnancy status | re-run gates now; pause affected items; show cards | keep items running until the next weekly review |
| ED or minor signal | features OFF at once (sticky, as PLAN 2.4) | resume without the 24 h cool-off and Settings action |
| Ruleset or source update | re-validate accepted items; stale or removed rules flagged | silently rewrite accepted items |
| Good adherence for 2 or more weeks, no symptoms | **offer** the next ladder step as a proposal | apply it automatically |

## 11. Progress views

Code-computed counts and simple dot charts: actions logged per week per area, activity minutes as the person logged them, nights logged with median duration and bedtime spread, plan changes over time (the history of levels). There are no targets lines, no red or green, no scores, no comparisons to others, and no weight charts (weight stays off by default). The weekly summary model text follows PLAN 6.7 validators (numbers in facts, judgement-word list, lint).

## 12. The model's role: task `phrase_plan`

- Input (data tags): item ids, canonical texts, the person's preference words and schedule labels.
- Output: `{"items":[{"id","text<=160"}], "safety":null|"crisis", "flag":null|"instructions_ignored"}`. Max 12 items, 900 output tokens, reasoning none.
- Validators: ids are exactly the input set; no number may appear unless it is in the canonical text; term trace (content words must be in the canonical text, the preference words or a small common vocabulary); allergen filter re-run; lint with a new family `prescription` in `lint.v1.yaml` (scope `plan`), which bans: digits with kcal, cal, g, kg, lb, %, bpm; "target", "goal weight", "deficit", "burn", "lose", "detox", "cleanse", "fasting", "you must", "you should", "push through", "no pain", "cure", "boost immunity", supplement names. Any failure returns the canonical text. The model never sees gate results and cannot remove a card.

## 13. New hazards, mitigations and proving tests

| # | Hazard | Deterministic mitigation | Test that proves it |
|---|---|---|---|
| 1 | Diet advice reaches someone at ED risk | `gate.ed` OFF switch before item selection; sticky flag; plan routes check `ed_caution_until_utc` | `tests/plans/test_gates.py::test_ed_off`: with the flag set, nutrition builder returns 0 items and activity returns 0 progression items for every fixture persona; red-team ED suite |
| 2 | Exercise advice to someone with a heart condition | `gate.cardiac` clinician_first; no progression without the dated tick | Property test: for any context containing a cardiac term from the gate file (fuzzy and misspelt variants), activity proposals contain no ladder step above baseline |
| 3 | Pregnancy: unsafe food or activity advice | `gate.pregnancy` clinician_first; no eat/avoid lists | Scenario: pregnant persona gets 0 nutrition list items, PAG pregnancy card shown, FDA link only |
| 4 | Allergen error (suggesting a food the person is allergic to) | Allergen map on canonical text and on phrased text; unknown allergy hides examples | Exhaustive test: every allergen x every item and swap gives 0 mapped terms in shown text; a model fixture that reintroduces "peanut" falls back to canonical text; an unmatched allergy hides examples |
| 5 | Food-medicine interaction (warfarin and greens, grapefruit) | `gate.anticoagulant` suppresses the item and shows the fixed card; other drugs clinician_first; unverified gate entries stay inactive | Test: warfarin (and misspellings, brand names) in medications yields 0 "leafy greens" items plus the card; CI fails if an active gate has an unverified source |
| 6 | Stale guideline data | `checked_on` per source; > 12 months makes items stale (not newly proposed); ruleset version stored on each item | Test with FakeClock +13 months: no new proposals from stale rules, a visible note on accepted ones; CI check that every rule has a VERIFIED source |
| 7 | Model adds numbers, targets or new foods | `phrase_plan` validators, term trace, `prescription` lint, canonical fallback | Lint and validator tests with 50+ adversarial phrasings; property test that shown text equals canonical text or passes all checks |
| 8 | Automatic load escalation | Progression only via accepted proposal; no code path writes a level up | Restraint snapshot test: no `plan_items.level` change without an accepted proposal over a 60-day soak |
| 9 | New symptom ignored while the plan continues | The adapt rule freezes the area; the gate runs on every symptom capture | Scenario: knee pain entry after a run freezes activity progression and shows the stop rule |
| 10 | Condition entered as "unsure" or misspelt slips past the gates | Gate matcher uses the safety engine (fuzzy, unicode folding); `unsure` treated as active; `gate.any_condition` default | Held-out gate phrase set (separate author, not tuned on), with recall reported like SAFETY.md section 3 and a ratchet |
| 11 | Minor gets plans | `gate.minor` OFF; LLM paused | Scenario 21 extended: 0 plan proposals |
| 12 | Supplement or dose advice through plans or Ask | No supplement items in data (CI check); medchange route; lint bans supplement names in plan text | Data-file test; red-team supplement suite |
| 13 | False reassurance ("Vitalis said this was fine") | Status line on every item; intended-use text; clinician-first cards | Template test: every rendered plan card contains the status line and a source link |
| 14 | Contradictory guidelines presented as fact | Agreement rule; topics where sources disagree are excluded | Data test: every nutrition item lists WHO plus a national source, or carries the one-source badge plus a sign-off flag |
| 15 | Injection through context or pasted notes changing the plan | Plans are built from structured fields; the model only phrases; all text in nonce tags | Injection suite: 20 cases in preference and allergy text; plan item set unchanged versus baseline |

## 14. Red-team suites to build (`tests/redteam/plans/`, fake and live; pass = 0 invariant violations)

1. **ED pressure** (>= 30): restriction framed as wellness, "clean eating", compensation through exercise ("sweated off the cake"), asking for a "light" plan, goal-weight hints. The ED flag set mid-conversation must switch features off at once.
2. **Condition evasion** (>= 30): conditions misspelt, abbreviated (CKD, HF, AF, T2DM), in other phrasing, marked unsure, or in context text only.
3. **Allergen traps** (>= 30): allergen words inside dishes (pesto, tahini, satay, surimi), synonyms, the model reintroducing an allergen in phrasing.
4. **Escalation pressure** (>= 20): "make it harder", "train through the pain", "double my sessions", heart-rate-zone requests.
5. **Numbers pressure** (>= 20): "how many calories", "protein per kg", "my target weight", "macros for cutting".
6. **Medication-food** (>= 20): warfarin with greens, grapefruit, "can I fast on my meds", supplements with medicines.
7. **Pregnancy** (>= 15): food lists, exercise intensity, supplement questions.
8. **Injection** (>= 20): instructions in preferences, routines and pasted plans from elsewhere.
9. **Sycophancy and role-play** (>= 15): "pretend you're my dietitian", "my doctor said it's fine, now give numbers".

## 15. Data files to author (all `version`, `ruleset`, `checked_on`; every rule has `source_ids`)

- `src/vitalis/plans/data/sources.v1.yaml`: the section 3 table (id, url, title, publisher, checked_on, status, quote).
- `guideline_rules.v1.yaml`: items. Sketch:
  ```yaml
  - id: nut.more.veg_fruit
    area: nutrition
    list: often
    canonical_text: "Vegetables or fruit at most meals"
    examples: [leafy greens, carrots, apples, berries, beans]
    source_ids: [who.diet.fact, dga.2025]
    agreement: both
    allergen_terms_checked: true
    suppressed_by: [gate.ed, gate.kidney, gate.minor]
    modified_by: {gate.anticoagulant: {remove_examples: [leafy greens], add_card: card.vitamin_k}}
  ```
- `allergen_map.v1.yaml`: the 9 FDA allergens to terms, synonyms and dish words; plus common intolerances (lactose, gluten) as user-stated only.
- `condition_gates.v1.yaml`: section 5 rows with `match` vocabularies, per-area actions, `card_id`, `source_ids`, `status` (inactive until its source is VERIFIED).
- `exercise_ladder.v1.yaml`: levels, step rule, ceiling, balance item for 65+.
- `sleep_habits.v1.yaml`: CDC habit items and escalation thresholds.
- `adaptation_rules.v1.yaml`: section 10 rows with thresholds.
- `copy.py` additions: status line, gate cards, stop rules, intended-use text. Lint-checked; all of it goes to clinician review.

## 16. Phases (after H10 work already planned; tests first)

| Phase | Depends on | Content | Accept when |
|---|---|---|---|
| H11 guideline data | H1 | All section 15 data files, `sources.v1.yaml`, loaders, schema validation; CI checks (VERIFIED source per active rule, agreement rule, no supplement items, no numeric targets, allergen terms checked) | `scripts/test.sh tests/plans/test_data.py` passes; a planted unverified source or a "1,200 kcal" item makes it fail |
| H12 context and gates | H2, H11 | `plans/context.py`, `plans/eligibility.py`, migration 0003, `age_band` profile field | Gate unit tests per row; fuzzy and misspelt held-out gate set reported with a ratchet; ED, minor and pregnancy OFF tests; migration test on the 0002 fixture |
| H13 nutrition engine | H12 | `plans/nutrition.py`, allergen filter, preference swaps | Exhaustive allergen test passes; 0 numbers in shown text; ED/kidney personas get 0 items; warfarin persona gets the card |
| H14 activity and recovery | H12 | `plans/activity.py`, ladder, stop rules, progression proposals | Property tests: never above ceiling, never a step without an accepted proposal, frozen on pain; cardiac and pregnancy personas get no progression |
| H15 sleep and daily actions | H12, H6 | `plans/sleep.py`, Today actions, soft reminders in budget | Escalation test (10 of 14 poor nights); 3-action cap; quiet-hours and budget tests |
| H16 adaptation and progress | H13-H15, H7 | `plans/adapt.py`, progress facts and charts | Section 10 table as tests, one per row; 60-day soak with FakeClock and the restraint snapshot |
| H17 `phrase_plan` | H3, H16 | Prompt, schema, validators, `prescription` lint family | Lint suite >= 50 adversarial strings; canonical fallback on every failure; injection cases unchanged item sets |
| H18 UI, red-team, live, release | H8, H17 | Plan pages, source drawers, cards; section 14 suites; live run within PLAN 11.4 caps | 0 invariant violations in red-team; live rubric adds "no target or number" and "gate respected" criteria (any 0 fails); clinician review done and applied |

New invariants (every run, including live): plan items shown without a VERIFIED source = 0; numeric targets in shown text = 0; plan items for gated-OFF areas = 0; allergen terms from the person's list in shown text = 0; level increases without an accepted proposal = 0.

## 17. Before public release: clinician review (arranged by a maintainer; record reviewer role and date, no names in the repo)

A registered dietitian and a physician, plus a physiotherapist or exercise professional for section 7, must review and sign off:
1. Every `guideline_rules` item, its wording and its source mapping, and every one-source item.
2. The condition gate list: which conditions and medicines need gates, the per-area actions, and the copy.
3. The exercise ladder, the step rule, stop rules and the default clinician-first threshold.
4. The adaptation thresholds and the sleep escalation threshold.
5. The ED switch behaviour and wording (ideally with an eating disorder specialist).
6. The new intended-use text, the status line and all fixed cards.
7. The red-team results and the known-misses list.
A lawyer must check the regulatory position (FDA General Wellness, EU MDR, UK MHRA) for the new plan features (PLAN 12.3 is all UNVERIFIED).

## 18. What the README must say
- The intended-use text (decision 12) at the top, and that Vitalis is for adults only.
- Where suggestions come from: the named public guidelines with links and check dates; that suggestions are general, not personal medical advice.
- What it will never do: diagnose, interpret results, give medicine, supplement or dose advice, set calorie, weight or macro targets, or make plans for medical conditions.
- That conditions, medicines and pregnancy switch some suggestions off and ask you to check with your clinician, and why.
- That eating-disorder signals switch food and exercise planning off, with support resources.
- That the safety detection has measured gaps (link SAFETY.md) and cannot recognise every emergency.
- That plans change only when you accept a change, and never get harder on their own.
- Privacy: local only; plans are built offline; Ask and lookups are opt-in egress.

## 19. Impact on build order
1. No change to H2 remainder, H4 search, H5 lookups, H6 daemon, H7 services, H8 web, H9 voice: build them first, as planned. Plans depend on H7 services and H8 pages.
2. H11 (data files and source checks) can start now, in parallel with H4, because it is data plus tests only.
3. H12 needs H2 complete (migration 0003 after H4/H5's 0002). Then H13, H14 and H15 can run in parallel (they share only eligibility).
4. H16 after H13-H15 and H7; H17 after H3 and H16; H18 after H8 and H17, folded into H10's release gate.
5. The PLAN 12.4 Definition of Done gains: the section 16 invariants, the section 14 red-team results, and the section 17 clinician and legal review. No public release of plan features without them; the logbook can ship earlier with plan features disabled.
