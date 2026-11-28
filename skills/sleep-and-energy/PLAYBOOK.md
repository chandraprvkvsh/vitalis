## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Note: In bed by half ten, up twice in the night, awake at 6.
```
```json
{"items":[{"kind":"sleep","source_quote":"In bed by half ten, up twice in the night, awake at 6","fields":{"bed_text":"In bed by half ten","wake_text":"awake at 6","quality_as_stated":"up twice in the night"}}],"questions":[]}
```
No total length is invented.

### Example 2
```text
Facts: nights_with_sleep_logged: 4, median_sleep_minutes: 400.
```
```json
{"summary":"Sleep was logged on 4 nights, with a median of 400 minutes.","prompts":[]}
```
Only the counted numbers appear, and no judgement word.
