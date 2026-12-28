# Local web UI (phase H8)

`vitalis serve [--port N]` starts the UI on `127.0.0.1` only (default port 8765; there is no `--host` option). One uvicorn
worker, server-rendered Jinja pages, plain HTML forms and one small stylesheet. No JavaScript is needed or shipped, no
build step, no CDN, no web fonts. The app is called Vitalis on screen; the package is still `vitalis`.

## Layers

- `web/app.py` app factory (`create_app`), `web/server.py` (`serve`), `web/core.py` (context, session, render, flash,
  forms), `web/security.py`, `web/bodycap.py`, `web/copy.py` (page wording), `web/views.py` (view models, lint on plan
  text), `web/queries.py` (read-only SELECTs), `web/writers.py` (the few writes no service covers), `web/routes/*`.
- Records are written only through `vitalis.services`. Exceptions, all one transaction with a user audit row and
  `origin='user'`: settings (`repo.set_setting`), reminders and appointments (`repo.insert_*`), and `config.toml` for quiet
  hours (the daemon reads quiet hours from that file). No service exists for these yet.
- The model and the planner only create proposals. The web layer never calls a model except through
  `services.capture`, `services.ask`, `services.summaries` (all of which run the code gate first).

## Pages

| Path | What it does |
|---|---|
| `/` Today | At most three daily actions (tick, skip), log-today prompts, next reminders, quiet hours status |
| `/log` | Free-text box (proposals, never records), quick-log forms for food, symptom, activity, sleep, mood, measurement, lab; recent entries; labs as printed |
| `/log/batch/{id}` | Proposals with the source words marked, Accept / Edit / Reject, clarification chips, Accept all (disabled when flagged, pasted or unanswered) |
| `/profile` | Age band and adult confirmation, region, pregnancy question, goals, conditions and medicines as typed, allergies, preferences, activity choices, free-text intake |
| `/plans`, `/plans/{nutrition,activity,sleep,daily}` | Gate cards first; every item shows the status line, source link, quote and check date; accept; step offers; read-only topics for the clinician; stale-data message; off for a minor or unconfirmed adult |
| `/trends` | Counts and numeric series as tables plus inline SVG (coordinates only; no judgement words) |
| `/ask` | Question -> the exact minimised query -> Send or Cancel -> cited answer, "No reliable source found", or fixed copy for blocked categories |
| `/reminders`, `/appointments` | Only what the person sets; clinician questions |
| `/summaries` | Weekly counts; optional phrasing that falls back to the fixed template |
| `/settings` | Quiet hours, nudge budget (never above 3), label opt-in, endpoint host masked (never the key), search status, export, import, forget (typed phrase) |
| `/settings/appearance` | Theme, accent, density, text size, motion, optional shortcuts, Today card show/hide and order, reset (`docs/CUSTOMISING.md`) |
| `/settings/notifications` | Master and per-kind switches for neutral nudges, quiet hours, budget, minimum gap, snooze, test button, status line, inbox |
| `/doctor` | Plain status: schema, daemon heartbeat, endpoint, search, data freshness, unconfirmed rows (must be 0), safety event counts |
| `/safety` | Region helpline text from `safety/copy` and the coverage statement |

Every page ends with the coverage statement (`COVERAGE_STATEMENT`), the not-medical-advice line and a link to `/safety`.
A blocked category (crisis, red flag, medicine change or dosing, interaction, eating disorder, minor, pregnancy) renders
the fixed card only: no model call, no backstop call, no model text, and the person's words are not echoed.

## Security (all in `tests/web`, with mutation checks in `test_web_mutation.py`)

Host allowlist (`127.0.0.1:port`, `localhost:port`), Origin check on every non-GET request (missing or `null` refused),
per-session CSRF double submit (`hl_csrf` cookie, `SameSite=Strict`, `HttpOnly`; form field or `X-CSRF-Token`), strict CSP
(`default-src 'self'`, no inline script or style), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`,
`Cache-Control: no-store`, no CORS headers (OPTIONS is refused), Jinja autoescape with no `|safe` or `Markup` anywhere
(a test greps the web folder), `next` redirects limited to same-site paths, request body caps, import file cap.
The ask preview token is single use and kept only in memory; at Send the query is rebuilt and must equal the one shown.

## Reword seam

`plans/reword.py` (H17) exports `reword_plan(plan, *, tasks, gate, preferences, allergens, gate_ctx) -> RewordResult`.
`services/plans.py` had assumed `reword_plan_items(items) -> {id: text}`, which does not exist. The seam now accepts a
`PlanReworder` (wraps the real function, gates included) and re-checks the result (same item count, no new number, lint,
length). With no reworder the fixed text is shown. A reworder that changes nothing is not reported as "reworded".
The web pages do not call it yet (no model call on a page view); wiring it needs an explicit person action.

## Snapshots

`docs/ui-snapshots/*.html` are static copies of each page from invented data (forms do not work in a snapshot). Regenerate:
`VITALIS_WRITE_SNAPSHOTS=1 scripts/test.sh tests/web/test_web_snapshots.py`.

## Not verified

No real browser was used: layout, focus order, zoom and dark mode are checked only by markup tests and reading the CSS.
No axe or Playwright run. `<details>` for Edit and `autofocus` on the alert card are standard but untested in a browser.
