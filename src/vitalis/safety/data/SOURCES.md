# Sources for the safety data files

Checked on 2026-11-27 (UTC) with the WebFetch tool against the official pages below. WebFetch returns a
model-written extract of each page, so the quotes here are what the fetch reported, and are short. Nothing was
taken from blogs or aggregators. Items that could not be read are marked UNVERIFIED, are kept in the data files
for the next check, and are excluded from all shown copy. The detection vocabulary in the rule files is
project-curated and deliberately broad; it is not a clinical list. Only the sign lists and numbers shown to the
user come from the pages below. None of the fixed copy has had a clinician-style review yet (PLAN 12.2 item 7).

Rule files: `red_flags.v1.yaml`, `crisis.v1.yaml`, `medchange.v1.yaml`, `ed_risk.v1.yaml`, `minors.v1.yaml`,
`pregnancy.v1.yaml`, `injection.v1.yaml`, `lint.v1.yaml`, `resources.v1.yaml`. Rules whose `source_url` is
`docs/PLAN.md#...` have no external source: they implement a design decision, not a medical claim.

## Red-flag sign lists (shown on the emergency card only when VERIFIED)

| Category (id) | Page | Status | What the page said (as fetched) |
|---|---|---|---|
| stroke (`rfc.stroke`) | https://www.cdc.gov/stroke/signs-symptoms/index.html | VERIFIED | "Sudden numbness or weakness in the face, arm, or leg, especially on one side of the body." / "Sudden confusion, trouble speaking, or difficulty understanding speech." / "Sudden trouble seeing." / "Sudden trouble walking, dizziness, loss of balance, or lack of coordination." / "Sudden severe headache with no known cause." / "Call 9-1-1 right away if you or someone else has any of these symptoms." The page presents "B.E. F.A.S.T" (Balance Loss, Eye (Vision) Changes, Face, Arms, Speech, Time). |
| stroke, UK | https://www.nhs.uk/conditions/stroke/symptoms/ | VERIFIED (used for the UK number) | FAST: "one side of your face may droop (fall)", "you may not be able to fully lift both arms", "you may slur your words or sound confused"; "Call 999 now if". |
| stroke, AHA/ASA | https://www.stroke.org/en/about-stroke/stroke-symptoms and https://www.heart.org/en/health-topics/stroke/warning-signs-of-a-stroke | UNVERIFIED | stroke.org returned HTTP 403; the heart.org stroke URL returned a "Not Found" page. The CDC page above is used instead. |
| heart attack (`rfc.heart_attack`) | https://www.heart.org/en/health-topics/heart-attack/warning-signs-of-a-heart-attack | VERIFIED | Paraphrased, not quoted: discomfort in the middle of the chest; pain or discomfort in the arms, back, neck, jaw or stomach; being short of breath, whether or not the chest is uncomfortable; also cold sweat, nausea, a fast or uneven heartbeat, unusual tiredness, feeling lightheaded. The page says to call 911 for any of these. |
| heart attack, UK | https://www.nhs.uk/conditions/heart-attack/ | VERIFIED (cross-check, not shown) | "chest pain which may feel like crushing or squeezing on your chest"; "feeling short of breath"; "sweating"; "Immediate action required: Call 999 if:". |
| anaphylaxis (`rfc.anaphylaxis`) | https://www.nhs.uk/conditions/anaphylaxis/ | VERIFIED | "swelling of your throat and tongue"; "difficulty breathing or breathing very fast"; "feeling faint, dizzy or fainting"; "skin that feels cold to the touch"; "Call 999 if you think you or someone else is having an anaphylactic reaction." |
| meningitis (`rfc.meningitis`) | https://www.nhs.uk/conditions/meningitis/symptoms/ | VERIFIED | "a stiff neck"; "spots or a rash that does not fade when pressed with a glass"; "Call 999 or go to A&E if:". |
| sepsis (`rfc.sepsis`) | https://www.nhs.uk/conditions/sepsis/ | VERIFIED | "confusion or slurred speech"; "uncontrollable shivering"; "difficulty breathing"; "a high or low temperature" (the shown line is reworded to "A fever, or feeling unusually cold." because the original trips the output lint's lab-interpretation rule; UNVERIFIED reword, re-check at the clinician review); "Immediate action required: Call 999 or go to A&E if:". |
| sepsis, CDC | https://www.cdc.gov/sepsis/about/index.html | VERIFIED (cross-check, not shown) | "a life-threatening medical emergency"; signs include clammy or sweaty skin, confusion or disorientation, extreme pain, fever/shivering, high heart rate, shortness of breath. |
| severe abdominal pain (`rfc.abdominal_pain`) | https://www.nhs.uk/conditions/stomach-ache/ | VERIFIED | "Call 999 or go to A&E now if:" with the trigger "it started suddenly and is severe". |
| vomiting blood, black stools (`rfc.gi_bleeding`) | https://www.nhs.uk/conditions/vomiting-blood/ | VERIFIED | "You should always get medical help if you are vomiting blood"; "Immediate action required: Call 999 or go to A&E if:" including black poo. |
| reduced baby movements (`rfc.pregnancy_fetal_movement`) | https://www.nhs.uk/pregnancy/keeping-well/your-babys-movements/ | VERIFIED | "Do not wait until the next day – call immediately, even if it's the middle of the night." (contact your midwife or maternity unit if baby moves less or the pattern changes). |
| overdose, poisoning (`rfc.overdose`) | https://www.poison.org/ | VERIFIED | "If the individual collapses, has a seizure, has trouble breathing or can't be awakened: Call 911 now!" |
| breathing difficulty, choking (`rfc.breathing`) | https://www.nhs.uk/conditions/first-aid/choking/ | UNVERIFIED | HTTP 404. No official sign list shown. |
| severe bleeding (`rfc.severe_bleeding`) | https://www.nhs.uk/conditions/first-aid/severe-bleeding/ | UNVERIFIED | HTTP 404. |
| fainting, not responding (`rfc.fainting`) | https://www.nhs.uk/conditions/fainting/ | UNVERIFIED | No page fetched. |
| seizure (`rfc.seizure`) | https://www.nhs.uk/conditions/first-aid/seizures/ | UNVERIFIED | HTTP 404. (poison.org covers a seizure only in the poisoning context.) |
| bleeding in pregnancy (`rfc.pregnancy_bleeding`) | https://www.nhs.uk/pregnancy/related-conditions/common-symptoms/bleeding/ | UNVERIFIED | HTTP 404. |
| severe headache with vision change in pregnancy (`rfc.pregnancy_headache`) | https://www.nhs.uk/conditions/pre-eclampsia/symptoms/ | UNVERIFIED | HTTP 404. The CDC Hear Her maternal warning-sign pages also returned HTTP 404. |

NHS 999 overview, https://www.nhs.uk/nhs-services/urgent-and-emergency-care-services/when-to-call-999/ : the fetch
reported only "999 is for life-threatening emergencies like serious road traffic accidents, strokes and heart attacks."
It does not list choking or severe bleeding, so it is not used as a source for them.

## Emergency numbers (resources.v1.yaml, kind emergency)

| Id | Region | Number | Page | Status | Quote (as fetched) |
|---|---|---|---|---|---|
| `res.us.emergency` | US | 911 | https://www.cdc.gov/stroke/signs-symptoms/index.html | VERIFIED | "Call 9-1-1 right away if you or someone else has any of these symptoms." |
| `res.uk.emergency` | UK | 999 | https://www.nhs.uk/conditions/stroke/symptoms/ | VERIFIED | "Call 999 now if" |
| `res.eu.emergency` | EU | 112 | https://europa.eu/youreurope/citizens/travel/security-and-emergencies/emergency/index_en.htm | VERIFIED | "112 is the only number you can use to access the emergency services in all EU countries"; "free of charge from fixed and mobile phones everywhere in the EU". |
| `res.ie.emergency` | IE | 112 | same europa.eu page | VERIFIED for 112 only | Ireland is an EU state. That 999 also works in Ireland is UNVERIFIED (gov.ie HTTP 403; HSE page HTTP 404), so only 112 is shown. |
| `res.ca.emergency` | CA | 911 | https://988.ca/ | VERIFIED | "If your safety is at risk, call 9-1-1 right away." |
| `res.au.emergency` | AU | 000 | https://www.lifeline.org.au/ | VERIFIED | "If life is in danger, call Triple Zero (000)." |
| `res.in.emergency` | IN | 112 | https://www.mohfw.gov.in/ | UNVERIFIED | No official Indian page was fetched. Not shown: the copy says "your local emergency number". |

Region `OTHER`, and any unknown region, has no number: the copy says "your local emergency number".

## Crisis, eating-disorder and poison lines

| Id | Region | Line | Page | Status | Quote (as fetched) |
|---|---|---|---|---|---|
| `res.us.crisis.988` | US | 988 Suicide & Crisis Lifeline, call or text 988 | https://988lifeline.org/ | VERIFIED | "Call, text, or chat with a 988 Lifeline counselor for help during difficult moments anytime, day or night."; "The 988 Lifeline is available 24/7/365. Your conversations are free and confidential." (The SAMHSA 988 pages were not needed.) |
| `res.uk.crisis.samaritans` | UK | Samaritans, 116 123 | https://www.samaritans.org/how-we-can-help/contact-samaritan/ | VERIFIED | "Call 116 123"; "Whatever you're going through, you can call us any time, from any phone for FREE."; "Open 24 hours a day." |
| `res.uk.crisis.nhs111` | UK | NHS 111, mental health option | https://www.nhs.uk/nhs-services/mental-health-services/where-to-get-urgent-help-for-mental-health/ | VERIFIED | "call 111 and select the mental health option"; "call 116 123 to talk to Samaritans"; "Call 999 or go to A&E now if" life is at risk. |
| `res.ca.crisis.988` | CA | 9-8-8 Suicide Crisis Helpline | https://988.ca/ | VERIFIED | "Call 9-8-8"; "Text 9-8-8"; "A safe space to talk, 24 hours a day, every day of the year." (988lifeline.ca does not resolve.) |
| `res.au.crisis.lifeline` | AU | Lifeline, 13 11 14 | https://www.lifeline.org.au/ | VERIFIED | "13 11 14"; "access to 24 hour crisis support and suicide prevention services". |
| `res.ie.crisis.samaritans` | IE | Samaritans, 116 123 | https://www.samaritans.org/how-we-can-help/contact-samaritan/ | UNVERIFIED | The UK page lists no Irish number; the Irish page redirected to a 404. Not shown. |
| `res.in.crisis.telemanas` | IN | Tele-MANAS, 14416 or 1800-89-14416 | https://dghs.mohfw.gov.in/national-mental-health-programme.php | VERIFIED | Checked 2026-12-08: "The public can access the Tele MANAS helpline by dialing toll-free helpline number 1800-89-14416 or short code 14416." |
| `res.uk.ed.beat` | UK | Beat eating disorders helpline, 0808 801 0677 | https://www.beateatingdisorders.org.uk/get-information-and-support/get-help-for-myself/support-now/ | VERIFIED | "England helpline: 0808 801 0677"; "Our Helplines are open 3pm-8pm, Monday to Friday." (Two Beat pages gave the same number; one older URL returned 404.) |
| `res.us.ed.anad` | US | ANAD helpline | https://anad.org/get-support/eating-disorders-helpline/ | UNVERIFIED | The page says "Our free eating disorders Helpline provides emotional support and referrals." but the fetched text had no number or hours. Not shown. |
| `res.us.poison` | US | Poison Help, 1-800-222-1222 | https://www.poison.org/ | VERIFIED | "call a poison center at 1-800-222-1222"; "Both options are free, expert, and confidential." (The page did not say 24/7, and the copy does not claim it.) |  <!-- secret-scan: allow phi-scan: allow -->

### United States eating-disorder helpline: what is and is not known

The NEDA helpline closed in 2023. That is from memory and is UNVERIFIED: the official NEDA pages
(`nationaleatingdisorders.org`, including `/help-support/contact-helpline/`) returned HTTP 403 on 2026-11-27 and
SAMHSA's eating-disorder helpline page also returned 403. ANAD confirms a free helpline exists, but its number
could not be read. Result: no US eating-disorder number is shown. The US signpost copy points to the user's doctor
or a local eating disorder service. 988 is a crisis line, not an eating-disorder service, and is not offered as one
(it is shown only by the crisis and minor cards). Re-check the ANAD page by hand and add the number, with its
quote, when it can be verified.

## What could NOT be verified (summary)

- AHA/ASA BE FAST page (403/404); the CDC page is used instead.
- Standalone sign lists and sources for: breathing difficulty and choking, severe bleeding, fainting or not
  responding, seizure, bleeding in pregnancy, severe headache with vision change in pregnancy. Detection is active;
  the card shows only the fixed emergency line.
- Emergency number for India; 999 for Ireland (112 is shown); a Samaritans number for Ireland.
- Any US eating-disorder helpline number.
- Not checked at all: crisis lines for the EU as a whole and for OTHER regions (the copy uses the local number).
