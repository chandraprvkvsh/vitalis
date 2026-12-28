# Sources for the plans data files (phase H11)

Checked on 2026-11-28 with WebFetch against the pages below, except `pag2.exec`, whose PDF was saved and read with
`pdftotext`, so its quotes are exact. WebFetch returns a model-written extract: the other quotes are what the fetch
reported as verbatim, short (the tool caps quotes at about 125 characters, so some are sentence fragments), and
were not independently diffed against the live page. Only primary sources (CDC, WHO, ODPHP/HHS, realfood.gov for the
2025-2030 Dietary Guidelines, NIDDK, MedlinePlus, FDA, PMC for the AASM consensus) are used. Nothing is from blogs
or aggregators. Review is due 12 months after `checked_on`; after that the loader blocks plan generation.

Not clinician-reviewed. Word choices in item text, the `matches` vocabularies, and every allergen term other than
`fda_named_terms` are project-curated (see the file headers). Design-tier gates (`design.addendum1`) quote
`docs/ADDENDUM-1.md`, not a health source.

| Source id | Page | Status | Date on page | Used for |
|---|---|---|---|---|
| `pag2.exec` | https://odphp.health.gov/sites/default/files/2019-10/PAG_ExecutiveSummary.pdf | VERIFIED (PDF text read) | 2nd edition | activity items, chronic condition, pregnancy and safe-activity gates |
| `pag2.top10` | https://odphp.health.gov/our-work/nutrition-physical-activity/physical-activity-guidelines/current-guidelines/top-10-things-know | VERIFIED | updated 2025-11-19 | move more and sit less (corroboration) |
| `cdc.pa.adults` | https://www.cdc.gov/physical-activity-basics/guidelines/adults.html | VERIFIED | 2023-12-20 | smaller chunks, strength days |
| `cdc.pa.older` | https://www.cdc.gov/physical-activity-basics/guidelines/older-adults.html | VERIFIED | 2025-12-04 | balance item (65+), abilities |
| `cdc.pa.chronic` | https://www.cdc.gov/physical-activity-basics/guidelines/chronic-health-conditions-and-disabilities.html | VERIFIED | 2025-12-04 | diabetes and cardiac gates (corroboration) |
| `cdc.pa.pregnancy` | https://www.cdc.gov/physical-activity-basics/guidelines/healthy-pregnant-or-postpartum-women.html | VERIFIED | 2025-12-04 | pregnancy gate (corroboration) |
| `who.pa.fact` | https://www.who.int/news-room/fact-sheets/detail/physical-activity | VERIFIED (two lines only) | 2026-11-04 | any amount is better than none (corroboration) |
| `who.diet.fact` | https://www.who.int/news-room/fact-sheets/detail/healthy-diet | VERIFIED | 2026-01-26 | fruit and vegetables, whole grains, pulses, free sugars, salt |
| `dga.2025` | https://realfood.gov/ | VERIFIED (lines on the site; the full PDF was not read) | 2025-2030 edition | whole foods, vegetables and fruit, whole grains, added sugars, processed food, water |
| `cdc.sleep` | https://www.cdc.gov/sleep/about/index.html | VERIFIED | 2024-05-15 | sleep habit items, provider signpost |
| `aasm.2015` | https://pmc.ncbi.nlm.nih.gov/articles/PMC4434546/ | VERIFIED | SLEEP 2015;38(6):843-844 | adult sleep duration information line |
| `fda.allergens` | https://www.fda.gov/food/nutrition-food-labeling-and-critical-foods/food-allergies | VERIFIED | current as of 2026-03-11 | nine major allergens, named examples, labelled ingredient names |
| `niddk.lactose` | https://www.niddk.nih.gov/health-information/digestive-diseases/lactose-intolerance/definition-facts | VERIFIED | reviewed 2018-02 (old: re-check) | lactose intolerance terms |
| `niddk.celiac` | https://www.niddk.nih.gov/health-information/digestive-diseases/celiac-disease/definition-facts | VERIFIED | reviewed 2020-10 (old: re-check) | gluten terms |
| `mlp.ed` | https://medlineplus.gov/eatingdisorders.html | VERIFIED | 2024-05-16 | ED gate |
| `fda.pregnancy.food` | https://www.fda.gov/food/people-risk-foodborne-illness/food-safety-pregnant-women-and-their-unborn-babies | VERIFIED only as a link title; no list | content current 2024-03-05 | pregnancy gate link |
| `niddk.ckd.diet` | https://www.niddk.nih.gov/health-information/kidney-disease/chronic-kidney-disease-ckd/eating-nutrition | VERIFIED | reviewed 2025-01 | kidney gate |
| `mlp.warfarin` | https://medlineplus.gov/druginfo/meds/a682277.html | VERIFIED | revised 2026-03-15 | anticoagulant gate |
| `design.addendum1` | docs/ADDENDUM-1.md | local design text, not a health source | 2026-11-28 | minor and prescription gates |

## Not opened or not read (UNVERIFIED, in `unverified.v1.yaml`, never loaded)

- MyPlate (`https://www.myplate.gov/`): DNS failure.
- WHO 2020 physical activity guideline publication: not opened; only the fact sheet lines are used.
- Full 2025-2030 Dietary Guidelines document: not read.
- FDA pregnancy food avoid list: the page only shows link titles.
- `gate.food_drug_other` (MAOI, lithium): MedlinePlus lithium URL returned 404; no MAOI page opened.
- Exercise step size and the 14-day interval: design choices, not evidence.

The FDA "Questions and Answers" labelling page (edition 5) returned HTTP 404 and is not used.
