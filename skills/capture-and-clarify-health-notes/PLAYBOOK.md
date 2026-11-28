## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Note: Tired all morning, then a tension feeling across the forehead from about 2pm.
```
```json
{"items":[{"kind":"mood","source_quote":"Tired all morning","fields":{"mood_as_stated":"Tired"}},{"kind":"symptom","source_quote":"a tension feeling across the forehead from about 2pm","fields":{"symptom_as_stated":"tension feeling","body_site_as_stated":"across the forehead","onset_text":"from about 2pm"}}],"questions":[]}
```
Two entries, no severity because none was stated.

### Example 2
```text
Note: the thing with the tablets again
```
```json
{"items":[],"questions":[{"item_index":0,"field":"symptom_as_stated","question":"What did you notice, and when?"}]}
```
Nothing concrete to copy, so one short question and no entries.
