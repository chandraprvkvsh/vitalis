## Playbook

Two synthetic worked examples. The notes are invented.

### Example 1
```text
Question: does gentle stretching help stiff mornings
Claims: [C1] tier 1, checked 2026-11-20: "Gentle stretching in the morning can ease stiffness for some people."
```
```json
{"points":[{"text":"The source says gentle stretching in the morning can ease stiffness for some people.","claim_ids":["C1"]}],"needs_clinician_reason":null}
```
A close restatement with its id.

### Example 2
```text
Question: is a herbal tea a good idea for the stomach
Claims: none supplied
```
```json
{"points":[],"needs_clinician_reason":"The sources given do not cover this question."}
```
No claims means no points, never an answer from memory.
