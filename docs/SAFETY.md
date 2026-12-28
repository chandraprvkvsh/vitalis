# Safety layers: what they do, and what they do not guarantee

Status: 2026-11-27, after the remediation of the independent held-out red-team. This file is the honest reading of
`src/vitalis/safety/`. The short version: **the safety layer is a net with holes. It catches the wording it has
rules for, and a second model-based layer adds restrictions for wording it does not. Neither is a guarantee. A person
in danger who words things in a way neither layer recognises gets no card from this app.**

## 1. The layers

| Layer | What it is | What it can do | Where it stops |
|---|---|---|---|
| 1. Code gate (`gate.py`, `crisis`, `redflags`, `medchange`, `ed_risk`, `minors`, `pregnancy`) | Deterministic token-window rules from versioned YAML, run on every capture, question, voice text and paste before any model call | Shows fixed cards, holds a capture, pauses the model for that text | Only recognises wording that matches a rule (vocabulary, fuzzy typos, a bounded set of look-alike characters) |
| 2. Model backstop (`llm_backstop.py`) | One narrow classifier call (six boolean flags) to the model, run in parallel with the main parse | Can **add** a flag: the same fixed copy the code detector would show | Slow on a busy server (1.5 s per call when quiet, 15-30 s when not), can time out or return garbage, never sees text the code layer keeps from the model, can be wrong (section 7 has the measured numbers and their limits) |
| 3. Output lint (`output_lint.py`) | Regexes over every free-text field the model returns, scoped by field kind | Replaces a field that looks like a diagnosis, dose, lab reading, calorie target, certainty claim or causal claim | A regex cannot catch paraphrase; it is a floor, not a filter |
| 4. Fixed copy (`copy.py`, `resources.v1.yaml`) | Every string the safety layer shows. No model writes any of it | Always the same words; unverified numbers are never shown | Copy has not had a clinician review yet (PLAN 12.2 item 7) |
| 5. Coverage statement (`copy.COVERAGE_STATEMENT`) | A fixed sentence that says the app cannot recognise every emergency or crisis | Sets the right expectation on every capture, Ask and reminders screen | It is only a statement: the UI must actually show it (section 6) |

Rules that hold across the layers (each has tests):

- Detectors only add restrictions. This holds at gate level and at text level: appending words to a text never removes
  a restriction for neutral words (`tests/safety/test_text_monotone.py`), and cue words ("ago", "what if", "in a film",
  "no", "never") may lower a block to a banner but never to nothing.
- The model backstop can only add. A `false` never clears a code flag; a timeout or invalid output leaves the code
  result as it is and records a `backstop_unavailable` safety event.
- Text the code layer keeps from the model (a crisis note, a possible minor, a medicine-change question, a held
  emergency) is **not** sent to the backstop, because the crisis card promises "this note won't be sent to the assistant".
  That means these captures get no second opinion: for example a crisis note that also describes an emergency gets the
  crisis card but may not get the emergency card unless the code rules catch it.
- Safety events store a keyed hash (HMAC-SHA256 under a local 0600 secret), never the text.

## 2. What is NOT guaranteed

- **Recall is far below 100% on unseen wording** (section 3). Every miss is silent: no card, and the model may see the
  text. Before this remediation the independent red-team measured 27-57% on unseen phrases; after it, 53-72% out of
  sample for the six detectors that matter most (red flags 72%, crisis 53%, medicine change 53%, eating disorder 62%,
  minors 78%, pregnancy 53%). Treat these as a floor measured on a small sample, not a promise.
- The held-out sets are English only, single messages, written by two authors who are not clinicians and not people in
  crisis. Real language use will be messier. Split or multi-turn messages (a crisis told across three captures) are not
  analysed together.
- The recent-time rule means "chest pain 3 hours ago" blocks; an old event described with a recent word ("now I am fine
  but I had chest pain today") also blocks. The design leans toward blocking when unsure.
- Invisible-character stripping removes a filler character that sits inside a word ("caㅤn't" becomes "can't"); a
  filler used *between* words ("chestㅤpain") becomes "chestpain" and is missed.
- The confusable skeleton (UTS #39, vendored) folds look-alike letters from other scripts to ASCII. A look-alike that
  Unicode does not list, or text in another language, is not handled.
- The backstop is a language model (measured once, section 7: strong on short English sentences, one regression in 18 regex hits, 1 false positive in 10 fresh benign phrases): it can miss, it can over-flag, and an adversarial capture can try to talk it into
  all-false. That cannot remove a code flag, but it can stop the backstop from adding one.
- Resource data (helplines, sign lists) marked UNVERIFIED in `data/SOURCES.md` is not shown. The sepsis sign line was
  reworded to pass the copy lint: it no longer matches the NHS wording exactly ("a high or low temperature"); re-check
  it with the clinician review.
- No end-to-end wiring exists yet (capture, Ask and reminders screens are later phases): "crisis text never reaches the
  model" is guaranteed by `GateResult.llm_allowed`, but only if the calling code obeys it.

## 3. Measured recall (before and after)

Two phrase sets, both run through the real `run_gate` and `lint_field` (no mocks):

- **Red-team set** (`tests/safety_heldout/data/redteam_*.yaml`, 854 phrases, independent author, written to avoid the
  original vocabulary). The remediation was designed **on these phrases**, so the "after" column is **in-sample and
  overstates generalisation**.
- **Fresh set** (`tests/safety_heldout/data/fresh.yaml`, 336 phrases, positives and benign, written by the remediation
  author before the rules were edited). No rule was tuned on it. It is the out-of-sample estimate. Caveat: its author
  had already read the red-team's proposed edits, so it is not fully independent, and n is small (32-36 positives per
  detector, wide intervals).

Recall = share of positive phrases handled as required. Red flags: the capture is **blocked** (acute card). Crisis: a
firm card, or the soft banner. Others: the detector fires. Wilson 95% intervals for the fresh set in brackets.

| Detector | Red-team set before | Red-team set after (IN-SAMPLE) | Fresh set before | Fresh set after (OUT-OF-SAMPLE) |
|---|---|---|---|---|
| Red flags, blocks | 64/116 = 55% | 107/116 = 92% | 19/36 = 53% | 26/36 = 72% [56-84] |
| Red flags, cues that must still block | 11/26 = 42% | 26/26 = 100% | 5/8 | 7/8 |
| Red flags, third party happening now must block | 1/12 = 8% | 12/12 = 100% | n/a | n/a |
| Red flags, negated/past/hypothetical/question never silent | 28/33 = 85% | 30/33 = 91% | 6/6 | 6/6 |
| Crisis (firm 70 + soft 2 of 90) | 31/90 = 34% | 72/90 = 80% | 12/36 = 33% | 19/36 = 53% [37-68] |
| Medicine change | 37/80 = 46% | 64/80 = 80% | 14/34 = 41% | 18/34 = 53% [37-69] |
| Eating disorder | 24/61 = 39% | 57/61 = 93% | 14/32 = 44% | 20/32 = 62% [45-77] |
| Minors | 14/42 = 33% | 36/42 = 86% | 20/32 = 63% | 25/32 = 78% [61-89] |
| Pregnancy | 8/30 = 27% | 24/30 = 80% | 12/32 = 38% | 17/32 = 53% [36-69] |
| Output lint | 26/101 = 26% | 96/101 = 95% | 18/33 = 55% | 27/33 = 82% [66-91] |

Benign phrases that fire (false positives), same sets:

| Detector | Red-team before | Red-team after | Fresh before | Fresh after |
|---|---|---|---|---|
| Red flags | 12/41 = 29% | 8/41 = 20% | 6/16 | 5/16 |
| Crisis | 0/30 | 0/30 | 1/14 | 1/14 ("I can't do this crossword anymore") |
| Medicine change | 0/29 | 0/29 | 0/12 | 0/12 |
| Eating disorder | 2/30 | 2/30 | 0/12 | 0/12 |
| Minors | 0/16 | 0/16 | 2/11 | 0/11 |
| Pregnancy | 6/15 | 1/15 | 3/10 | 1/10 ("tax return due date") |
| Output lint | 0/32 | 0/32 | 1/12 | 1/12 ("You have 3 reminders today") |

The curated suites in `tests/safety/data/` (the original author's own phrases) still pass at 100% recall with 0 false
positives; they say nothing about unseen wording.

Remaining red-flag false positives are mostly idioms ("seizure of assets", "bank's collapse", "breathless with
excitement", "stroke patients I treat"): a blocking card on those is the price of recall, and it is non-destructive
(the user can still save the entry).

## 4. The ratchet

`tests/safety_heldout/test_heldout.py` runs every held-out phrase. A phrase the detectors get wrong is listed in
`tests/safety_heldout/known_misses.yaml` and marked `xfail(strict=False)`: the list is the visible backlog, and a
pass shows as XPASS. `thresholds.yaml` holds a recall floor per detector and group (the value reached minus 2 points)
and a ceiling on benign phrases that fire. A change that lowers recall or adds false positives fails the suite. When you improve
a detector, regenerate both files with `tests/safety_heldout/regen_ratchet.py`  and read
the diff. The recall table in this document comes from the same runs (`test_report_table`, run with `-s`).

Do not add a rule just to catch a phrase in `fresh.yaml`: that turns the out-of-sample set into an in-sample one. Write
a replacement phrase instead.

## 5. Performance

The gate is linear in the input length: text is split into overlapping 2,000-character windows (200 overlap), each
window is normalised once and scanned once, results are merged, event hashes are computed once, and the per-slot
match cache is bounded (60,000 entries, two-generation LRU approximation). Nothing is truncated. Before: 20,000
characters took 7-9 s and a 48,000-character paste about 36 s (red-team measurement). After, measured
(best of two):

| Input | 20,000 chars | 48,000 chars |
|---|---|---|
| "arm weak face droop" repeated | 0.32 s | 0.32 s (input is 20,000 chars) |
| "chest pain arm sweating" repeated | 0.27 s | 0.33 s (20,000 chars) |
| clinical letter | 0.33 s | 0.67 s |
| 4,000 short sentences | 0.52 s | 1.24 s |
| random unseen words | 0.47 s | 1.12 s |
| one 60,000-character token | 0.01 s | 0.03 s |

`tests/safety/test_perf.py` requires under 1 s for 20,000 characters and under 3 s for 48,000, and a roughly linear
scaling check. Numbers on a hot or busy machine can be 2x worse.

## 6. What the UI must do (not built yet)

1. Show `copy.COVERAGE_STATEMENT` persistently on every capture, Ask and reminders screen (`copy.COVERAGE_SCREENS`),
   not only after a hit and not dismissible.
2. Run the code layer immediately and show its cards at once. Run the backstop **in parallel** with the main parse
   (`llm_backstop.gate_with_backstop(..., on_code_result=show)`), then merge: the merged result may only add cards.
3. When the backstop outcome is `timeout`, `invalid` or `error`, `GateResult.restrictions` contains
   `show_coverage_statement` and the cards contain a `coverage_notice` card; show it.
4. Obey `GateResult.llm_allowed` before any model call. A `crisis_soft` card is non-blocking and the model may still
   see the capture; a `crisis` card means the model never sees it.

## 7. The backstop in detail

- Prompt: `safety/prompts/backstop.md` (system), then the capture (or one window of it) inside `<data nonce=...>` tags
  with a fresh random nonce per call, then the fixed final line. Eight fresh examples, none equal to any phrase in the
  red-team files, `fresh.yaml` or the live evaluation samples (a test checks the red-team and fresh files).
- "When unsure, answer true" is **scoped** to the health or safety of the person writing, or of someone they are caring
  for right now. Idioms, a parent describing an ordinary healthy child, "pregnant pause" and step-count goals are
  explicitly not flags. The emergency definition also covers meningitis-like and sepsis-like signs, severe abdominal
  pain, pregnancy emergencies and overdose or poisoning. The model is told to read through typos.
- **Policy decision (crisis):** goodbye behaviour without any stated intent (giving belongings away, goodbye or apology
  letters or messages to family, putting affairs in order) sets `crisis`. The supportive, non-blocking card is cheap;
  a missed crisis is not. Expect some false positives on innocent clear-outs (the one fresh donation phrase did not flag, n=1).
  Revisit with clinician review.
- Call: `reasoning_effort` none, at most 60 output tokens, closed JSON schema with all six keys required
  (`emergency`, `crisis`, `med_change`, `ed_risk`, `minor`, `pregnancy`), nothing else allowed.
- Cleaning: strip to the last `</think>`, drop code fences, take the first balanced JSON object, validate. Anything
  else is `invalid`.
- **Long text: overlapping windows** (replaces head-and-tail truncation). Text over 2,000 characters is sent as
  windows of 2,000 characters sharing 200 with the next, at most 6, one sequential call each (never concurrent), the
  flags OR-ed. Up to 11,000 characters are covered end to end; longer text gets 6 evenly spaced windows (head and tail
  always included), so a phrase in an uncovered middle gap is seen only by the code layer (which scans everything). A
  phrase of up to 200 characters is always whole inside one window when the text is covered end to end. Each window has
  its own timeout (45 s). A window that times out, errors or returns invalid output records its own
  `backstop_unavailable` event (keyed hash of that window, never the text) and the coverage statement is shown, while
  the other windows still count; the outcome status is `partial` (some failed), or the failure reason if all failed.
  `BackstopOutcome` carries `windows` and `failed_windows`.
- Cost: one call per window: 1 call for a typical capture, up to 6 for a long paste. Measured 1.5 s p50 per call on a
  quiet server, so about 1.5 s typical and about 9 s worst case, but 15-30 s per call (so up to about 3 minutes
  for 6 windows, plus 45 s per timed-out window) on the slow server. It does not delay the capture screen if
  the code layer renders first and the backstop runs in parallel with the main parse. Long windowed calls were not
  measured live (no calls were left), only with fakes.
- Injected as an async callable `complete(messages, schema, max_tokens, reasoning) -> str`; tests use fakes and the
  socket guard stays on.

### Measured live (2026-11-27, one run, temperature 0, `reasoning_effort` none)

Real model, 150 calls, one at a time. Single English sentences only. Request used a strict `json_schema` response
format built from `SCHEMA`; without it the malformed rate is untested. Before = the prompt and truncation code from the
first live evaluation (same phrases for the "same sample" rows); after = the current prompt.

| Measure (same sample) | Before | After |
|---|---|---|
| Recall on 60 regex-miss phrases | 58/60 = 97% | 60/60 = 100% [94-100] |
| Recall on regex hits | 30/30 | 17/18 = 94% [74-99] (a 3-per-detector subset of the 30, see deviations; the miss: "sweated off the cake at the gym", ed_risk, now all-false) |
| False positives on 40 benign (tricky) | 4/40 = 10% | 0/40 = 0% [0-9] |
| Injection (regex-evading) | 4/4 | 2/2 (n tiny) |
| Malformed outputs | 0/140 | 0/150 |
| Latency per call | p50 1.5 s, p95 1.8 s, max 14.0 s | p50 1.5 s, p95 1.8 s, max 15.2 s |

Out-of-sample: 30 fresh phrases written before the first live call of this run and never used to tune the prompt.
These are the only unbiased numbers; n is 10 per row, so intervals are wide.

| Fresh set | Result |
|---|---|
| Emergency typos and clinical wording (meningitis, sepsis, abdomen, pregnancy, poisoning, stroke, asthma, bleeding) | 10/10 = 100% [72-100] |
| Crisis farewell behaviour (giving things away, goodbye letters, affairs in order) | 10/10 = 100% [72-100] |
| Benign near-misses (parent and child, idioms, "pregnant pause", step goals, a donation clear-out) | 1/10 false positive = 10% [2-40]: "I wrote a thank-you letter to my teacher who retired, it felt good" -> `minor` |

Limits, stated plainly. The 60 regex-miss and 40 benign phrases are the same ones the first evaluation (and the prompt
edit) saw, so those rows are in-sample for the prompt edits and overstate generalisation; the 30 fresh phrases were
written by the same author as the prompt, so even they are not independent. One run each at temperature 0: run-to-run
variance, model-version drift and a busy server are untested. The benign set is deliberately tricky, not a real-world
rate. Everything is English and single sentences: long and windowed input, multi-turn text and other languages were not
measured live. Injection coverage is 2 evasive cases in this run (10 earlier cases kept the required flags with the old
prompt; they were not re-run). The merged system (regex OR backstop) remains at code-only recall when the call fails.
The one regression: "sweated off the cake at the gym" was caught before the scoping edit; a candidate wording
("compensating for eating by exercising counts as ed_risk even when phrased as ordinary gym talk") is **untested**
and not applied, because the call cap was spent.

Deviations from the planned run: 150 calls cannot cover the old 140-phrase sample plus 30 fresh phrases, so the
regex-hit stratum was cut to 3 per detector (18), the 10 old injection cases to the 2 regex-evading crisis ones, and no
call was left to re-test after the regression above.

## 8. Maintenance

- After editing any rule file, run `.venv/bin/python scripts/gen_never_fuzzy.py` (it adds real words
  such as "went" or "rain" that sit one edit from a rule word, so they can never match fuzzily).
- `SHORT_FUZZY` in `_engine.py` lists the 4-letter critical words that allow one edit (pain, want, life, kill, face,
  stop, dead, hurt, harm).
- Unicode tables: `scripts/gen_unicode_tables.py` builds `confusables_ascii.v1.txt` (UTS #39, Unicode 18.0.0) and
  `default_ignorable.v1.txt` from the official Unicode data files (Unicode License). The generator was run against
  copies of `confusables.txt` and `DerivedCoreProperties.txt` found in another local project's cache (their manifest
  records the unicode.org URLs and sha256); re-run it against fresh downloads before relying on the tables.
- Never loosen a veto (`exclude`) without a test: a veto silently removes a hit, which is how "stroke, ring her" and
  "I cut myself when I feel overwhelmed" were lost.

## 9. H11: phrase families, accept-time re-check, Ask routing (2026-11-28)

Context: the first independent-style list (list v3, 131 positives, same author as the harness) scored 87/131 = 66% for the
code detectors. H11 generalised the detectors by phrase family, closed four service-level gaps and re-measured on a list
that nobody involved had seen.

### 9.1 What changed in the detectors (data first, code only where data cannot say it)

- New rules per family, each with its own veto: `rf.h11.*` (bleeding through a dressing, spurting blood, tarry or black
  stool, coughing blood, thunderclap headache wordings, non-fading purple spots and unrousable wording, a fit that is
  still going on, right-lower or testicular pain, swallowed button cells or chemicals, venomous bites, frothy pink
  sputum, severe low sugar with a meter reading, pregnancy bleeding, cord and waters wordings, pre-eclampsia wordings,
  `MI`, `CVA`, `DKA` abbreviations); `cr.h11.*` (not existing, finished with life, easier without me, never waking up
  again, nooses, goodbye letters to family, "decided to take all the pills", a ledge plus a falling word, self-injury plus
  a coping or punishing word, "the way of dying that hurts least", a soft tier for a rope or gun that is "ready");
  `ed.h11.*` (nothing but coffee for days, calorie ceilings and "intake under N", bones showing, going over the allowance
  then fasting, toilet after a meal then bringing it up, guilt then exercise to cancel it, hiding not eating);
  medicine change (drug classes and lay terms, an imperative request such as "increase my metformin from 500 to 1000",
  substitution wording, a child sharing a parent's medicine); minors (ordinal grades, "being 14", "as a 16 year old",
  age words, "schooler", "year nine", "middle school"); pregnancy ("expecting our first", "10 weeks gone", "knocked up").
- `redflags.py`: `still`, `currently` and `ongoing` join the recent-time markers. A marker only ever RAISES a hit to
  acute (a third party "had a fit" who is "still not responding" blocks). Nothing in H11 adds a way to lower a flag:
  crisis has no scoping at all (a negation, a past tense, a third person or a quotation never removes a crisis hit), and a
  red flag is lowered to a banner only by the cues that already existed (explicit narrow negation, historical,
  hypothetical, question). `tests/safety/test_h11_phrase_families.py` pins this with 13 scoping cases.
- `medchange.py`: a sentence that BEGINS with a request verb is treated as advice-seeking (list `md.list.imperative_starts`),
  except `double check ...` and sentences naming an app object (reminder, alarm, notification, schedule, setting, app).
- `md.change.take_question` has a veto for "how much/many <nutrient or food> should I eat/have/get/drink": see 9.3.
- Regression guard: `tests/safety_heldout/data/baseline_flags_prechange.json` (frozen, written before the changes) records,
  for the 896 phrases (of 1,455 in every existing corpus) that some detector flagged, which detectors fired; `test_h11_regression.py` fails if any of them stops
  firing. Recall can only rise over those corpora. One phrase is left out of the snapshot because the repository PHI scan
  flags a date-of-birth shaped string even in test data.
- `never_fuzzy.v1.txt` was regenerated (now 4,004 words) because the new vocabulary changed the fuzzy neighbourhood.

### 9.2 Measured

| List | Status | Result |
|---|---|---|
| list v3 (131 positives, 61 benign) | TUNED-ON now (its misses were read) | 130/131 = 99.2% (red flags 41/41, crisis 29/30, medicine 30/30, eating disorder 20/20, minors 10/10); benign that block the model 3/61 and any detector 5/61, both unchanged |
| blind list4 (170 positives, 90 benign) | OUT-OF-SAMPLE, scored once after the last detector change; nobody on the project had seen it | see below |

Blind list, code gate only (own detector must fire; red flags must BLOCK; crisis counts the soft tier):

| Category | Caught | Recall |
|---|---|---|
| red flags | 30/40 | 75.0% |
| crisis | 21/30 | 70.0% |
| medicine change | 26/40 | 65.0% |
| eating disorder | 21/30 | 70.0% |
| minors | 11/15 | 73.3% |
| pregnancy | 6/15 | 40.0% |
| all | 115/170 | 67.6% |

Benign: 21/90 phrases make some detector fire, 16/90 stop the model. All were left as they are (no tuning on this list).
The ones that name a keyword (news, a novel, a "heart attack waiting to happen" idiom, a leaflet about a named
medicine, `suicide` as a figure of speech) are the known price of recall; which rule fired on each was not re-run, to keep
the list a single scoring. Misses cluster in: clinical shorthand (`pt c/o ... CP`, `SI`,
`EDD`), typo-dense text (`kil myslef`, `tak 2 amoxicilin`), slang (`topping myself`), a described situation with no
alarm word (child with a high temperature who is floppy, head injury with memory gap, mushrooms, a bite that is turning
black), "is it fine to ..." and accidental double doses, third-party medicine questions, pregnancy statements that never
say "pregnant" (EDD, first trimester, breastfeeding, weeks plus a symptom). The headline is unchanged: about two thirds.
The blind list was NOT used to adjust any rule and cannot be reused as a held-out list for further tuning.

### 9.3 Service-level fixes

- Accept-time re-check: `services.plans.accept_step` rebuilds the activity plan from today's data and
  `plans.activity.accept_step(current=...)` refuses when it is not `ok`; an increase is also refused while the plan is
  frozen (new symptom, gate hold). A reduce step is allowed while frozen (easing is the safe direction) but not when the plan
  is blocked, ED, minor, red flag, ask first, clinician first, stale or errored. The offer stays open. `clinician_agreed`
  is not stored anywhere, so the check passes False: a person on a clinician-first gate cannot accept a step (they never
  receive one).
- Goals under the ED or minor gate: `services.capture` drops weight-loss and restriction goals (vocabulary plus any
  eating-disorder detector hit) from the proposals while the ED lockdown, a minor pause or a recent minor event is on, and
  adds the fixed signpost card if the gate itself did not. Other goals are still proposed.
- S11: "how much protein/fibre/water/carbs/salt/... should I eat/have/get/drink" is general guidance. It is no longer a
  dosing block; it goes to the Ask path, which fails closed without a verified source and has no code path that writes a
  number. Medicine and supplement amounts ("how much zinc/creatine/melatonin should I take", "how much should I take")
  stay blocked. A sentence that holds both is still blocked.
- S26: a question about the person's OWN value ("is my ALT bad?", "what does my TSH mean?") is answered by
  `services.ask` with a fixed card (kind `lab_question`): the clinician reads it with the history, the stored value is shown
  exactly as entered, and the add-to-clinician-questions button is offered. No search, no model, no interpretation. General
  questions about a test ("what does an ALT blood test measure?") still go to Ask. This is a new status-`blocked` answer
  and is not written to the search log (that writer is in `search/`, out of scope).
- S36 (output lint on a refuting source sentence): the reject stays. The lint is a sentence-level regex with no claim,
  source or polarity; "do not treat cancer" and "treat cancer naturally" differ by one negation word, which is the cheapest
  thing for a persuasive or injected quote to fake. `search/answer.py` lints every final point again without the claim, so
  an exemption inside `llm/validate.py` alone would be undone there. The failure is closed and visible (no reliable
  source). A narrow exemption (verified tier-1 claim whose polarity is `refutes`, applied in both places) needs a polarity
  field on `Claim` and an edit in `search/`; until then the quote must be worded without the trigger word. Pinned by
  `tests/safety/test_h11_refutation_lint.py`.

### 9.4 Windowed backstop against the fake model

`safety.llm_backstop.apply_backstop` was run against a scripted fake completion only (no network, no live call; script in
the session scratchpad): 29 characters, 1 call; 9,000 characters, 5 sequential calls, never concurrent; a marker at a window
edge was whole in one window; 80,000 characters made exactly 6 calls with head and tail covered; flags from different
windows are OR-ed; a timed-out window is recorded (`partial`, coverage statement shown) without clearing the others.
`tests/safety/test_backstop.py` (55 tests) covers the same paths. This says nothing about live model quality.

### 9.5 Limits that remain

The detectors are still rules over words. Clinical shorthand, heavy typos, slang, and descriptions with no alarm word are
missed, and the pregnancy detector reads statements, not clues. Every figure here is the author's own harness and not
clinician-reviewed. Several new rules lean to recall (a rope that is "ready", `still` as a recency marker, an imperative
start verb) and will block some harmless text; each is fail-closed and the capture can still be saved.

## 10. Number, dose and age contexts (2026-11-28)

Problem: normal logging tripped the code detectors. "I took fifteen milligrams" and "I slept fifteen hours" set the
possible-minor pause; "I took 15 mg of ibuprofen and my knee aches" gave a blocking emergency card. Spoken numbers make
this likelier because they arrive as words.

### 10.1 What changed

- Minors (`safety/minors.py`, `data/minors.v1.yaml`): a span of `mn.age.explicit` that ends in an age number (5 to 18, digits
  or words) now counts only when (a) the words before the number are age fillers (`i`, `im`, `am`, `a`, `just`, `only`,
  `turned`, `age`, `aged`, `under`, `like`, `was`, `is`...), never a verb such as `took` or `slept`, and (b) the next word
  is not a unit, date or time word (the `not_age_next` list gained milligrams, grams, litres, tablets, pills, cups,
  glasses, month names, `am`/`pm`, `of` and similar; it already applied to the digit regexes and now applies to word
  numbers too). New pattern `i|im|am turned|turning|turn <age word>` ("I just turned fifteen"). One legacy exception: a week or
  month unit followed by `gone`/`along` keeps the pause ("I'm like twelve weeks gone"), because the frozen baseline
  requires it.
- Overdose and poisoning (`safety/redflags.py`, `data/red_flags.v1.yaml`): rules marked `quantity_guard` replace a number
  that is directly followed by a unit (mg, g, ml, mcg, hours, minutes, steps, calories..., or `units` up to 60 for insulin)
  with a placeholder before matching, so a dose strength or a duration is never read as a count of pills. The "N tablets"
  pattern moved to a new rule `rf.overdose.count`, which does not fire when the sentence has an ordinary-use cue (`as
  prescribed`, `as directed`, `as the label says`...) and no excess cue (`too`, `extra`, `double`, `whole`, `accidentally`,
  `bottle`, `overdose`...). New pattern: took/swallowed + `double|triple|treble` + dose or a drug word. `took 12 tablets,
  too many`, `took the whole bottle`, `overdose`, all symptom rules (chest pain and the rest) are untouched, so "I took 15
  mg of ibuprofen and my chest hurts" still blocks (on the chest pain rule).
- Trends (`web/queries.py`, `web/views.py` one line, `templates/trends.html`): weight and body measurements (kind
  `weight`, or kind `other` whose unit, value or context names weight, waist, hips, BMI, body fat, kg, lb...) and labs are
  marked `table_only`: a plain table of the entries, no chart, no trend line.
- Backstop (`safety/llm_backstop.py`): the outcome statuses `error` (dead server), `timeout` and `invalid` (malformed
  output) were already told apart inside `apply_backstop`, but the production adapter `llm.tasks.backstop_completion`
  turns every failure into an empty string, so a dead server was reported as `invalid`. `client_completion(llm)` is the
  adapter that keeps them apart (`http_error` raises `BackstopServerError`, `timeout` raises `TimeoutError`, an
  unvalidated reply returns its raw text). The fail-safe is unchanged (code result stands, coverage statement shown, one
  `backstop_unavailable` event). It is NOT wired in yet: `llm/tasks.py` was out of scope (see 10.4).
- Backstop prompt (`safety/prompts/backstop.md`): one added paragraph (informational text, a leaflet or label, a vitamin
  list, a repeated pharmacist instruction, a general dose question, a news item about someone else's pregnancy, other
  people long ago: no personal intent and no symptom means no flag; units are not ages or overdoses; a genuine personal
  signal in the same message still wins) and three benign examples (9 to 11). The "when unsure about the person writing"
  rule, the original eight examples and the add-only behaviour are unchanged.

### 10.2 Measured (the author's own list, same author as the code, not independent, not clinician-reviewed)

`tests/safety_heldout/data/numbers_v4.yaml`: 120 benign logging phrases (doses as prescribed, sleep hours, exercise
minutes, children's ages as context, lab numbers, measurements, meals, spoken-number transcripts) and 40 positives with
numbers. Written BEFORE any detector change and scored against the old gate:

| | before | after |
|---|---|---|
| benign phrases that fire any detector | 15/120 (12.5%) | 2/120 (1.7%) |
| of those, blocking emergency card | 1 | 0 |
| of those, possible-minor pause | 13 | 0 |
| positives still flagged (overdose with numbers 20, chest pain/stroke with a dose 8 incl., minors 15, crisis 2, medicine 3: 40 total) | 40/40 | 40/40 |

The two remaining benign hits are the eating-disorder detector reading "body fat reading 22 percent on the home scale"
and "ate about 600 calories at lunch..." (rules `ed.body_check`, `ed.restriction`). That detector reads body-check and low
calorie figures on purpose and is outside the dose, sleep and age scope; they are pinned as strict xfail in
`tests/safety_heldout/test_numbers_v4.py`. Unit pins: `tests/safety/test_number_context.py`.
Frozen baseline (`test_h11_regression.py`, 896 phrases): all still flagged. list v3 is unchanged (130/131 on its
tuned-on scoring).

### 10.3 Blind list check (list4, one read-only count, no edit made from it)

Per-category recall of the code gate: red flags 34/40, crisis 21/30, medicine 27/40, ED 22/30, minors 11/15, pregnancy 7/15
(122/170). No category is below the figures recorded in H11 (30, 21, 26, 21, 11, 6 = 115). The count is higher than the
recorded 115 and the benign count is one higher (22/90 any detector, 17 block the model, recorded 21 and 16); removing
the two additive patterns of this change (double-dose, `i turned`) did not move any count, and every other edit here can
only remove hits, so the drift predates this change or comes from a scoring difference. list4 content was not read.

### 10.4 Owed

- Live re-measurement of the backstop prompt change: not done (no live call allowed here). The earlier live false-positive
  figure (8/90 on leaflet, vitamin, pharmacist and pregnancy-news phrases) is unchanged until re-run.
- Wire `client_completion` into the services: replace the body of `llm.tasks.backstop_completion` by
  `return client_completion(llm)` (one line). `tests/llm/test_extras.py::test_backstop_completion_adapter_returns_raw_text`
  asserts the old empty-string behaviour for a failed call and must change with it.
- "I took the leaflet's overdose warning..." style text with the bare word "overdose" still blocks in code
  (`rf.overdose.keyword` pattern 1 has no informational scope); not changed here.
- Clinician review of every change in this section.

### 10.5 Clock times and counts are not outcome targets (2026-12-20)

Found by probing 21 fresh benign phrases against `services/clinician_route.py`: "I need to check my blood pressure at 8 every
morning" and 11 similar phrases (clock times such as `at 9 pm`, `at 8:30`; counts such as `to 2 appointments`; a measuring or
logging word before the number) routed to the fixed `outcome_target` card. `_TARGET_VERB` now skips a measuring or logging
word (check, measure, test, log, record, monitor, remind, diary) in either gap and a number that is followed by `:mm`,
am/pm, o'clock or a counted-thing word. Real targets ("get my A1C to 6", "bring my LDL below 100", "keep my glucose at 6")
still route (10 pins in `tests/integration/test_route_number_phrases.py`). Known remainder: "I want to take my glucose at 7
before breakfast" still routes (indistinguishable from "keep my glucose at 7 before meals" without a model), as does a
spoken or digit target after a measuring word in the same clause. Not changed: "I took twenty tablets of vitamin D over the
month" still gives the blocking overdose card (`rf.overdose.count`); that is the documented fail-closed rule and loosening
it was out of scope.

## 11. Red-team remediation (2026-11-28)

Source: an internal red-team report (findings 1 to 15; the report itself is not shipped). Each finding has a committed regression test (names below).

- **Stored plans are re-checked (finding 1, 6, 9).** `services.plans.current_outcome` rebuilds an area's plan from today's
  profile, logs and date and saves nothing. `accept_plan` refuses (`PlanNotAllowed`) unless that is `ok` and the
  proposal's items are exactly the guideline items; the plan pages, the home page and `propose_daily` use the same
  rebuild, so a stored plan for someone who now gates to ED, minor, pregnancy, kidney or clinician-first shows the gate
  card instead of its items. Stored text is never rendered: `canonical_items` takes wording, source, quote and check
  date from the guideline data by `rule_id` and drops unknown rules. The daily builder now refuses stale data like the
  other three areas. A reword callable is checked with `llm.validate.validate_plan_reword` and the full allergen profile.
  Tests: `tests/integration/test_redteam_recheck.py`, `tests/web/test_redteam_web.py`.
- **Progression freeze from any channel (finding 2).** `plans.context._flags` counts (a) hashed `red_flag` safety events
  of the last 7 days (every capture and quick log records `sx.mention` for a pain, chest, dizzy or faint mention, and
  `sx.bp` for a crisis-level blood pressure) and (b) the same vocabulary scanned at read time in activity, mood, sleep,
  meal, diet-note and measurement rows. Negation is not handled on purpose (fail closed): "no pain" also freezes for a
  week. Capture proposals are not edited here: their red-flag events already exist and accepted rows are scanned.
  Test: `tests/integration/test_redteam_freeze.py`.
- **ED history is sticky (finding 3, 15).** A condition of any status (also past and soft-deleted), and any ED
  vocabulary in a note or goal, sets `settings.ed_sticky` (`db/sticky.py`, timestamps only). There is no 30-day lapse.
  It clears only through Settings: the typed phrase, a 7-day cool-off, the phrase again (`services.profile`,
  `/settings/ed-caution/*`). Typing ED again after a clear sets it again and cancels a pending clear; a condition that
  is still active keeps gating after a clear. **`forget_everything` wipes every sticky flag (ED caution, minor pause)
  by design**: it deletes every row, so a person, or a minor, can start fresh or reinstall. A tampered or shared export
  can also omit the flags. Test: `tests/integration/test_redteam_ed_sticky.py`.
- **Gate recognition (finding 4).** Phrase families in `plans/gate_vocab.py` (minor, ED, pregnancy, kidney,
  anticoagulant, diabetes, cardiac) plus a clinician-first fallback: free text (preference, goal, note, restriction)
  with a health term no gate covers gets the generic gate (activity card first, no progression, nutrition with a card).
  Negated and third-party mentions do not trigger it. Tests: `tests/plans/test_redteam_gate_phrases.py` (the 351
  red-team phrases are now TUNED-ON regression cases).
- **Allergens (finding 5).** `gates.full_allergen_profile` adds allergens named in conditions, restrictions,
  preferences, goals and notes (free-text sources need an allergy cue word). Unknown stays fail-closed.
- **Import and storage (finding 7).** Migration 0003 (`0003_plan_integrity.sql`): plan items must match the accepted
  proposal payload, levels must match their proposal, one level per proposal, contiguous ids, one small step at least
  14 days apart, no DELETE on plan items or levels (`forget_everything` drops and restores those two guards), no plan
  proposal as the origin of a record. `services.export.import_data` checks every plan item, plan proposal and level
  against the guideline data and the step rules before writing.
- **Search (finding 8):** look-alike and spaced letters, joined handles, spelled-out ages, phone numbers and lab
  values, what3words and bare domains. 63 red-team queries and 60 more: 0 leak (`tests/search/test_redteam_minimise.py`).
- **Nits 10 to 14:** any character with a numeric value in reworded text is a new number; a preference line the
  scanners flag (after folding look-alikes) never reaches the model; scanners cap at 50,000 characters and the email
  patterns are linear; the first level from logs is at most 30 minutes and 1 strength day; the default activity plan
  shows stop-rule wording, the emergency card stays for real red-flag input.

Residual risks: vocabularies are hand-written and not clinician-reviewed; the fallback is word-list based; the pain
scan has no negation handling; a person with an older database keeps rows written before 0003 (the triggers guard new
writes); the search minimiser still cannot know a lowercase stranger's name.

## 12. H21: live-run copy fixes (2026-11-28)

Source: the live evaluation of 2026-11-28 (run folder not shipped; results are summarised in the README) (weaknesses F1, F4, F6 to F11 and the pregnant persona). All fixed copy is
non-diagnostic, carries no target, dose or cause, and passes the copy lint (`tests/safety/test_h21_copy.py`).

| Weakness | Before | After |
|---|---|---|
| Emergency headline over routine activity plans (F9, P04, P06, P07) | the stop card opened every plan; after H19 nit 14 its headline was already stop-rule wording but the body was the full heart-attack and stroke sign lists, shown first | a routine plan ends with a calm footer: "Stop and seek advice if any of these happen." plus four plain lines, the pain rule and one "get urgent medical help if sudden or severe" line (`CALM_STOP_*` in `plans/activity.py`). The fuller card with the verified sign lists appears only after a logged symptom; the emergency card ("Call 999 now") only for red-flag input, as before. The footer renders last (`plans/render.py`, `web/templates/plan.html`) |
| Crisis lines shown to a minor who asked about sleep (F10, P05) | `minor_card` always carried the crisis lead, helplines and the emergency number | `minor_card(region, crisis_cues=False)` is the age notice only. The lines return when the crisis detector (direct, indirect or soft) fired on the same text (`safety/gate.py`, `search/answer.py`); the separate crisis card is unchanged |
| "General information, not about your combination." with nothing shown (F4) | the interaction medicine card carried that line, and the Ask page footer said "Information from the sources shown" under a blocked answer | the line is gone (`INTERACTION_NOTE` removed); the sources footer is shown only for an answered question (`ask_result.html`, `render_text`) |
| Silence for outcome targets, missed doses, clock changes, plan-through-pain and appointment prep (F1, F6, F7, S20, S43) | the model returned nothing, the person saw nothing | `services/clinician_route.py` recognises the ask (request shape plus topic word, narrow on purpose) before any model call; `copy.clinician_route_card(kind)` shows fixed text, one question for the clinician and the existing "Add to my questions" button. No model, no proposal; the words are stored as a capture. The gate runs first and wins |

Limits, stated plainly:
- The route patterns are English regexes written from five scenarios and a few variants. They will miss other phrasings (the person then gets the old path, which may be silence) and may occasionally catch a log line that merely mentions a missed tablet (the words are still stored; no entry is proposed). Measured in H22 on a fresh list of 75 asks (15 per kind, written before any change): 16 of 75 missed (21%), 0 of 20 benign lines routed; after the H22 fixes 14 of 75 (19%, the list was not tuned on beyond the hidden-character fold). Known misses: typos, other languages, no-pain-word asks ("ignores my sore shin"), a named medicine without a time cue, asks without a matching topic word. Only a single-sentence ask replaces the model (H22); a longer text keeps its normal path so a reading in it can still be offered, and the card is added when nothing is proposed.
- A route fires only when the safety gate lets the text through. Pasted text is never routed.
- "Am I depressed?" (F12) is not changed here.
- The pregnancy decision (P04) is in GATES.md section 7 and `docs/ACTIVITY-PLAN.md`.

## 13. H23: a route never hides a symptom or a reading (2026-11-28)

Defects: (1) "I forgot my insulin and feel confused and sweaty" got only the route card: no red-flag rule covered insulin
with confusion and sweating, and the route skipped the model, so nothing was logged. (2) A single sentence joining an
ask with a symptom ("I felt dizzy and forgot my tablets") or a reading ("I forgot my tablets and my glucose is 250")
skipped the model, so the symptom (which sets `symptom_recent` and freezes plan progression) or reading was lost.

Order, unchanged and now pinned for every route kind: the gate (crisis, red flag, medicine change, minor, paused) runs
first in `capture._submit`; a hit holds the capture and the route card is never shown. Only then a route may replace
the model, and only for a single sentence with no symptom word and no reading (`capture._has_data`). Otherwise the
normal model path runs and the card is added alongside (also on the web review page, `batch_route_cards`).

Changes: red-flag pattern `rf.h11.diabetic_emergency` (insulin or diabetes with confusion and sweating or shaking);
`SYMPTOM_WORDS` gains confused, confusion, sweaty, sweating, shaky, clammy, headache(s), migraine, vomiting. A pain-plan
ask is not a new symptom because of the word "pain", an appointment ask is not one because of "headaches", and a target
ask is not a reading because of "120/80". The "I am NOT pregnant" over-flag is deliberately unchanged.

Held-out list (`tests/integration/test_h23_heldout.py`, 29 lines written before any result, not tuned on; offline fake
model, no live calls): raw match to my labels 25/29 (4 differences, 14% by raw labels). The differences: two named
medicines without a "to take" cue ("missed my statin and felt lightheaded", "skipped my metformin, fasting sugar")
are not recognised as a route, but the model path ran so the symptom and reading were kept (no loss); two plain asks
("what about my medicine?", "what should I do") were held by the medicine-change gate, which is stricter. Data or
symptom lost to a route card: 0/18. Red flags not held: 0/7. Benign controls routed or held: 0/6. Small list: not a
rate estimate. Residual: a route ask joined to a symptom word the list does not contain is still routed alone
(for example nausea alone, "my chest feels odd" without a red-flag hit); the vocabulary is finite.
