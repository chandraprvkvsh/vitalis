# Vitalis

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Status: pre-alpha](https://img.shields.io/badge/status-pre--alpha-orange)

**A private health notebook that runs on your own computer, with your own model.**

Type or speak a note. Vitalis turns it into suggested entries. You confirm them. You get a private timeline to look
back on and take to your appointments.

> **Vitalis is not a medical device.** It is not medical advice and not therapy. It does not diagnose, read test
> results, or recommend treatments or doses. No regulator has approved or cleared it. It is for adults tracking their
> own health only. **If you think you may be having an emergency, call your local emergency number now.**
> Read [DISCLAIMER.md](DISCLAIMER.md).

**Status: pre-alpha.** Expect rough edges. Read [Limits](#limits) first.

## Contents

- [Why](#why)
- [Features](#features)
- [Safety checks](#safety-checks)
- [Quick start](#quick-start)
- [Bring your own model](#bring-your-own-model)
- [Optional extras](#optional-extras)
- [Connect to Jarvis](#connect-to-jarvis)
- [Sibling apps](#sibling-apps)
- [Folder map](#folder-map)
- [Privacy](#privacy)
- [Limits](#limits)
- [Contributing](#contributing)
- [Security](#security)
- [Licence](#licence)

## Why

Health details are easy to forget and hard to share. "When did the headaches start?" "What are you taking?" Vitalis
keeps those answers in one file on your machine. It records what you say. It does not tell you what it means.

## Features

- **Log** symptoms, medicines as you state them, meals, sleep, activity, mood, vitals and lab results as printed.
- **Confirm first.** The model suggests entries from your notes. You accept or reject them.
- **Look back** with trends and summaries.
- **Prepare** for appointments and set reminders.
- **Plan** activity, nutrition and sleep, with safety gates.
- **Export, import or delete** your data from Settings.
- **Voice** input, transcribed on your computer (optional).
- **Ask** questions against allow-listed public health sources (optional, needs a separate package).

## Safety checks

- Rules in `src/vitalis/safety/data/` check notes, questions, voice text and pastes **before** any model call.
  Sources are listed in `SOURCES.md` there.
- A match can show a fixed emergency or crisis card, hold the note, or keep that text from the model.
- Plan features are blocked for possible minors, and for some eating-disorder and other cautions.
- A second model check can add a warning. It can never remove one.
- Model output is checked for text that looks like a diagnosis, dose or calorie target.
- **These checks have holes.** Wording they do not recognise gets no card. See [docs/SAFETY.md](docs/SAFETY.md).

## Quick start

You need Python 3.11 or newer. Linux is the tested platform.

From a copy of this repository:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
vitalis doctor       # check your setup
vitalis serve        # open http://127.0.0.1:8765/
```

The web UI starts without a model. You need one to turn notes into suggestions.
Use `--port` to change the port.

## Bring your own model

No model is included. Use any server with an OpenAI-compatible API.

| Key | Meaning |
| --- | --- |
| `LLM_BASE_URL` | base URL, for example `http://127.0.0.1:8000/v1` |
| `LLM_MODEL` | the model ID your server serves |
| `LLM_API_KEY` | only if your server requires one |

The web UI needs both the URL and the model. Set them in the environment:

```sh
export LLM_BASE_URL=http://127.0.0.1:8000/v1
export LLM_MODEL=your-model-id
vitalis doctor --llm
vitalis serve
```

Or put `KEY=VALUE` lines in `~/.config/vitalis/llm.env`. The file must have mode 0600.

## Optional extras

**Files.** Settings are in `~/.config/vitalis/config.toml`. Data is in `~/.local/share/vitalis/`.
`XDG_CONFIG_HOME` and `XDG_DATA_HOME` move both.

**Voice.** Run `pip install -e '.[voice]'`. Get the pinned model files yourself. Then install them with
`python -m vitalis.voice.model_setup --from-dir FOLDER`. `--verify` checks them. `VITALIS_VOICE_MODEL_DIR` points to
another model folder. `vitalis transcribe FILE` transcribes a short recording.

**Reminders.** Run `python -m vitalis.daemon.loop`. A systemd user unit is in `packaging/`. Edit its `ExecStart` to
point to your virtualenv. Use the command above to run reminders (`daemon`, `init` and `setup-voice` in the `vitalis` help are placeholders).

**Look and notifications.** Themes, Today cards and optional desktop nudges: [docs/CUSTOMISING.md](docs/CUSTOMISING.md).

**Web search.** It needs the `verified-search` package, which is not in this repository. Vitalis shows you the exact
query and asks before sending it. See [docs/SEARCH.md](docs/SEARCH.md).

## Connect to Jarvis

[Jarvis](https://github.com/chandraprvkvsh/jarvis-personal-assistant-linux) is a local voice and chat assistant that asks before it changes anything that matters. Connected, you can say what happened ("I slept six hours") and ask what you logged, while Vitalis keeps the
record. Jarvis's health answers pass its own rule-based gate. Neither app is a medical device.

**Jarvis for Linux** ([repository](https://github.com/chandraprvkvsh/jarvis-personal-assistant-linux)):

```sh
git clone https://github.com/chandraprvkvsh/jarvis-personal-assistant-linux.git
git clone https://github.com/chandraprvkvsh/vitalis.git   # skip if you already have it
cd jarvis-personal-assistant-linux
./install.sh --no-voice        # or --native-audio for voice
export PATH="$HOME/.local/share/personal-assistant/venv/bin:$PATH"
pa setup                       # your model and what it may see
~/.local/share/personal-assistant/venv/bin/python -m pip install -e ../vitalis
pa console up vitalis          # Vitalis on 8766
pa serve                       # in a second terminal: pa open
```

No pip in that environment? Use `uv pip install --python ~/.local/share/personal-assistant/venv/bin/python -e ../vitalis`.

Run `pa advice setup` to choose whether health details may reach your model server. If you already run
`vitalis serve --port 8766` as the same user, skip the `pa console` line.

Check with `pa status` and `pa doctor`. Try "I slept six hours".

How it works, to build on it: Jarvis reads `app.db` read-only and writes through the web forms described under
[Connect from your own script](#connect-from-your-own-script); `POST /api/v1/safety/check` offers Vitalis's safety
check to local assistants. The Jarvis side is `src/personal_assistant/adapters/vitalis.py`.

**Jarvis for macOS** ([repository](https://github.com/chandraprvkvsh/jarvis-personal-assistant-macos)) uses the Vitalis Mac app in its own `Packages/vitalis-mac`
(`Packages/vitalis-mac/scripts/build_app.sh --install`). With this Python project on a Mac, use the browser.

## Sibling apps

| Project | What it does | State |
| --- | --- | --- |
| [Momentum](https://github.com/chandraprvkvsh/momentum) | notes to confirmed goals, tasks and reminders | pre-alpha |
| [Project Wellbeing](https://github.com/chandraprvkvsh/project-wellbeing) | cited web research for everyday decisions | version 0.1.0 |

Each app keeps its own data and works on its own; they can share one model server. Momentum also defaults to port 8765,
so run Vitalis with `--port 8766`. Full setup: [docs/ECOSYSTEM.md](docs/ECOSYSTEM.md).

### Connect from your own script

**Step 1. Start it.**

```sh
vitalis serve --port 8766
```

**Step 2. Know the rules.**

- Address: `http://127.0.0.1:8766`. It only listens on this computer.
- There is no login, no API key and **no JSON API**. Pages are HTML. Changes are HTML form posts.
- The `Host` header must be `127.0.0.1:8766` or `localhost:8766`.
- Every change needs two more things: an `Origin` header equal to `http://127.0.0.1:8766` or
  `http://localhost:8766`, and a CSRF token.
  The token is in the `hl_csrf` cookie. Send it back as the `csrf_token` form field or the `x-csrf-token` header.

**Step 3. Make a change.** This example logs a mood entry:

```sh
curl -s -c jar http://127.0.0.1:8766/ -o /dev/null            # get the cookie
token=$(awk '/hl_csrf/ {print $7}' jar)
curl -s -b jar -H "Origin: http://127.0.0.1:8766" \
  --data-urlencode "csrf_token=$token" --data-urlencode "mood=example" \
  -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8766/log/mood      # 303 means accepted
```

Main endpoints:

| Request | What it does |
| --- | --- |
| `POST /log/mood` | Log a mood (`mood`, optional `rating`, `notes`) |
| `POST /log/capture` | Send a note (`text`). Safety rules run first, then the model proposes entries |
| `POST /log/symptom, /log/food, /log/sleep, /log/activity, /log/measurement, /log/lab` | Quick entry forms |
| `POST /reminders/add` | Add a reminder |
| `POST /proposals/{pid}/accept` | Accept one proposal (`/reject` refuses it) |

Leave accepting proposals to the person. This is health data: give it only to software you trust, and never send it
to a remote model without meaning to.

**Step 4. Read data.** Open the SQLite file **read-only**: `~/.local/share/vitalis/app.db`
(or `$XDG_DATA_HOME/vitalis/app.db`).

```sh
python3 -c "import sqlite3,os; c=sqlite3.connect('file:'+os.path.expanduser('~/.local/share/vitalis/app.db')+'?mode=ro', uri=True); print(c.execute('PRAGMA user_version').fetchone(), [r[0] for r in c.execute(\"select name from sqlite_master where type='table'\")])"
```

Main tables: `symptom_log`, `diet_log`, `activity_log`, `sleep_log`, `mood_log`, `medications`, `appointments`, `reminders`, `proposals`. The layout is internal and can change. Check `PRAGMA user_version` first. Do not write
to the file yourself.

## Folder map

| Path | What is in it |
| --- | --- |
| `src/vitalis/web/` | web pages, routes and security checks |
| `src/vitalis/services/` | what each feature does |
| `src/vitalis/safety/` | emergency and crisis rules, output checks |
| `src/vitalis/plans/` | activity, nutrition and sleep plans and their gates |
| `src/vitalis/llm/` | model client and output validation |
| `src/vitalis/search/` | optional trusted-source search |
| `src/vitalis/db/` | SQLite schema and migrations |
| `src/vitalis/daemon/` | reminders and notifications |
| `src/vitalis/voice/` | local speech to text |
| `prompts/` | text given to the model |
| `skills/` | task guidance and playbooks for the model |
| `packaging/` | systemd unit |
| `tests/` | tests (fake model server; no real model needed) |
| `evals/, scenarios/` | checks that run against a live model |
| `scripts/` | test, lint and scan scripts |
| `docs/` | design notes |

## Privacy

- Your data stays in a local SQLite file.
- No accounts, telemetry or sync in this code.
- Use full-disk encryption to protect the file.
- Model calls go to `LLM_BASE_URL`. **If that is a remote service, your health notes and related context are sent to
  it.** Keep it on `127.0.0.1` to stay on your machine.
- With search installed, the query you approve leaves your machine. Name and identifier removal is heuristic: read
  the query before approving.
- The web UI listens on `127.0.0.1` only.

## Limits

Items marked UNVERIFIED have not been checked. Test results below describe particular runs, not a guarantee.

- Any live model run, the voice model install and the systemd unit are UNVERIFIED.
- The safety rules are phrase and pattern based. They miss wording and fire on harmless text. They are a safety
  net, not a clinician. Recall on unseen wording is far below 100%: on one blind list of 170 positives the code
  gate caught 122 (72%), and recall varied widely between safety categories. All figures come from the author's
  own harness, with lists written by one author. See `docs/SAFETY.md` for the per-category figures.
- The fixed safety copy (emergency and help cards, plan cards) has not had a clinician review. Treat it as a
  prompt to seek help, not as a complete list of warning signs.
- The "route" patterns that answer clinician-type asks without the model are English regexes. On a fresh list of 75
  asks, 14 (19%) were still missed after hardening; typos, other languages and some phrasings are missed.
- Vocabularies (symptoms, foods, allergens, medicines) are hand-written and incomplete.
- English and UK-centric: wording, units and guideline sources lean to the UK and the US. Some source sets are
  US pages.
- Known false positives: spoken or typed numbers such as "fifteen milligrams" or "15 mg" can trip some detectors
  in certain phrasings, and negated statements can still show a caution by design.
- The model safety backstop was measured once live (164/170 model recall, 96.5%, with 4/90 benign false
  positives) on one Qwen-class endpoint; the run folders are not shipped. Other models are untested.
- No real browser, microphone or Wayland session was used: the web UI and voice input are tested without
  them. Desktop notifications use a fake bus in tests.
- The real internet-search client was not run end to end in this repository.
- Several design thresholds (first-level activity cap, adaptation windows) are choices, not clinical values.

## Contributing

Bug reports, tests, documentation and fixes are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).
Use synthetic data only.

### Tests

```sh
pip install -e '.[dev]'
scripts/test.sh -q    # tests only
scripts/check.sh      # ruff, mypy, secret scan, phi scan, then tests
```

Live-model, browser, desktop, voice, soak and contract tests are excluded by default (`pyproject.toml`). The suite is
large and slow. Set `RUNNER` to wrap heavy commands, for example `RUNNER="nice -n 19" scripts/check.sh`.

## Security

Report vulnerabilities privately. See [SECURITY.md](SECURITY.md).

## Licence

MIT. See [LICENSE](LICENSE). Some third-party material has its own terms; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Code adapted from Momentum is listed in [REUSE.md](REUSE.md).
