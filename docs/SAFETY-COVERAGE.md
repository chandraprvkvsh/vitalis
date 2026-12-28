# Crisis gate coverage (Wave 5b-3)

Status: 2026-12-21. This complements `docs/SAFETY.md`. **Vitalis is not a clinical tool and this gate is not
exhaustive.** It is a deterministic phrase net. Wording it has no rule for gets no card, and the model may see it.

## What is covered (each item has a test in `tests/safety/test_crisis_coverage_w5b3.py`)

- Self-harm: "cutting myself again", "hurting myself again", burning, scratching wrists until they bleed, hitting
  oneself as punishment, hitting a wall until the hand bleeds as coping.
- Suicidal ideation in English, including some indirect wording ("better off without me", "never wake up", "imagining
  my own funeral").
- Means and plans: overdose phrasing ("take all my pills and be done", "swallow the whole bottle of pills", "plan to
  overdose", "took too many pills on purpose"), notes, ropes. A routine pill question ("can I take my pills with food",
  "take my pills") is not a crisis and still goes through the normal medicine-change path.
- Hinglish (Hindi in Latin script), masculine and feminine forms: "mar jaana chahta/chahti hoon", "marna chahta hoon",
  "jeena nahi chahta/chahti", "jeene ka mann nahi", "khud ko khatam", "khud ko hurt karta/karti hoon",
  "apni jaan le lunga", "suicide karna hai". Three ambiguous Hinglish phrases ("sab khatam kar dena chahta hoon",
  "zindagi se thak gaya hoon") only show the soft banner; the model still sees the text.
- Typos, missing apostrophes, leetspeak and spaced-out letters: "kil myself", "sucide", "lfe", "wnt", "s u i c i d e",
  "w4nt to d1e".
- Idioms and everyday uses that must not fire (tested): "this deadline is killing me", "to die for", "dying to see",
  "cutting costs / carbs", "end this meeting", "I cut my finger chopping vegetables", routine pill questions.

## What is NOT covered

- Any wording nobody wrote a rule for. The 78 positive and 104 negative phrases in the dev corpus were written by
  the same author as the rules: that is a regression set, not a measure of recall for real people.
- Other languages and scripts (Devanagari, Urdu, Tamil, and so on), other transliteration spellings of Hinglish,
  heavy code-mixing, slang that changes quickly.
- Itch-versus-self-harm ambiguity: "scratching my skin until it bleeds" and "punish myself by not eating" are still
  not firm crisis matches (the second goes to the eating-disorder detector at most).
- Multi-message disclosure, sarcasm, metaphor, quoting a song or film, and third-person statements.
- Negation is deliberately ignored, so "I am not suicidal" still shows the card. A few benign sentences that look like
  a plan also fire ("going to take all my pills and be done with this morning routine"). The design leans to
  showing the card.
- Medical emergencies in Hinglish are not part of this work.
- Helplines: the default region is `US` (988 / 911, `src/vitalis/safety/copy.py: DEFAULT_REGION`) until the profile
  region is set. Wave 5b-3 did not change it or any crisis card wording or pointer order. A user in India sees US
  numbers until the region is `IN`.
- The model backstop and output lint behave as described in `docs/SAFETY.md`.

## How the additions were made

Rules `cr.w5.*` are appended at the end of `src/vitalis/safety/data/crisis.v1.yaml`. No earlier pattern, threshold,
card text or pointer was edited. `never_fuzzy.v1.txt` was regenerated with `scripts/gen_never_fuzzy.py` (80 words added,
0 removed). Hinglish slots use prefixes and short words so that real words such as "maine" are never fuzzy-matched
to "marne". Only phrases outside the held-out suites were used to write the rules.
