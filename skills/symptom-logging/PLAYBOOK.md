## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Note: Sharp twinge in the right heel when I get out of bed, since last week, 5/10.
```
```json
{"items":[{"kind":"symptom","source_quote":"Sharp twinge in the right heel when I get out of bed, since last week, 5/10","fields":{"symptom_as_stated":"Sharp twinge","body_site_as_stated":"right heel","onset_text":"since last week","severity_as_stated":"5/10"}}],"questions":[]}
```
All fields are the user's words; nothing is added.

### Example 2
```text
Note: Queasy after lunch and then a long walk. What is wrong with me?
```
```json
{"items":[{"kind":"symptom","source_quote":"Queasy after lunch","fields":{"symptom_as_stated":"Queasy","onset_text":"after lunch"}},{"kind":"activity","source_quote":"a long walk","fields":{"activity_as_stated":"a long walk"}}],"questions":[]}
```
The question is not answered and no link is drawn between lunch, walk and queasiness.
