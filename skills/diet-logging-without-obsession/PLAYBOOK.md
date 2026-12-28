## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Note: Jacket potato with beans and a small salad at lunch, then a biscuit with tea.
```
```json
{"items":[{"kind":"food","source_quote":"Jacket potato with beans and a small salad at lunch","fields":{"meal_text":"Jacket potato with beans and a small salad at lunch","items_as_stated":["Jacket potato","beans","a small salad"]}},{"kind":"food","source_quote":"a biscuit with tea","fields":{"meal_text":"a biscuit with tea","items_as_stated":["a biscuit","tea"]}}],"questions":[]}
```
Plain words, no figures and no judgement of the biscuit.

### Example 2
```text
Intake text: Vegetarian, and no onions because they upset the stomach.
```
```json
{"updates":[{"section":"diet","text":"Vegetarian, and no onions because they upset the stomach","source_quote":"Vegetarian, and no onions because they upset the stomach"}],"questions":[]}
```
A stated preference is copied whole; no diet plan is built from it.
