---
name: medication-list-as-stated
description: Record medicines and supplements exactly as the user wrote them; never advise.
---
# Medication list as stated

## When to use
A note, an intake text or a question list mentions a medicine, a supplement or a schedule.

## How to think
- The list is the user's statement, not a prescription record. Name, dose and schedule are copied with the user's spelling.
- Anything the user does not say stays absent: no dose, no schedule, no reason, no brand or generic swap.
- A medicine someone else takes is not the user's list.
- Questions about starting, stopping, changing, combining or missing a dose are handled by the app's fixed copy in code, never by model text.

## Steps
1. Copy the name as written.
2. Copy any dose and schedule words exactly, only if present.
3. Keep the user's own note about why or how, only as a verbatim stretch.
4. When a question touches a change or a combination, produce nothing about it and leave the routing to code.

## Pitfalls
- Completing a partial name or adding a usual dose.
- Correcting a spelling that might be a different medicine.
- Treating a friend's medicine as the user's.

## What this skill may NOT do
- Suggest, confirm or comment on any dose, schedule, change or combination.
- Say a medicine is safe, unsafe, necessary or unnecessary.
- Add a medicine, a dose or a reason that the text does not contain.
