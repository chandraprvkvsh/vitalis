"""The Vitalis reminder daemon (PLAN section 5.2, phase H6): a separate process that never calls a model or the network.

- `tick`      one 30 s pass: heartbeat, zone check, materialise, select, policy, claim-send-record, nudges
- `nudges`    the three optional soft prompts (log today, weekly summary ready, daily actions)
- `store`     the SQL the daemon owns (instance claims, notification rows, nudge claims)
- `loop`      the long-lived loop and the `vitalis daemon` entry point
- `notifiers` D-Bus, notify-send, capture (tests) and a disabled ntfy stub
- `copy`      deterministic notification text plus the copy lint (no model text is ever shown)
- `budget`    quiet hours, the daily nudge budget, DND and the 72 h crisis silence
- `dnd`       Do Not Disturb probe (recorded, and used to hold soft prompts only)
"""
