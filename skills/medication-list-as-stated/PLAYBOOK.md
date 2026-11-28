## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Intake text: Taking the small white thyroid tablet in the morning and a vitamin D one on Sundays.
```
```json
{"updates":[{"section":"medications","text":"the small white thyroid tablet in the morning","source_quote":"Taking the small white thyroid tablet in the morning"},{"section":"medications","text":"a vitamin D one on Sundays","source_quote":"a vitamin D one on Sundays"}],"questions":[]}
```
Names and schedules are the user's words; no dose is added because none was written.

### Example 2
```text
Note: A relative takes warfarin. Should the tablets be doubled up if one is missed?
```
```json
{"items":[],"questions":[]}
```
The relative's medicine is not the user's, and the missed-dose question gets no model answer: the app shows fixed copy.
