# Vitalis

Vitalis is a local-first personal health record with a cautious assistant. You type or speak notes; they become
proposals that you confirm, and then a private timeline: symptoms, medicines as you stated them, meals, sleep,
exercise, lab results exactly as printed, vitals, appointments and reminders.

**This is not medical advice and not a medical device.** It does not diagnose, interpret test results, or
recommend treatments or doses. See `DISCLAIMER.md`. If you think you may be having an emergency, call your
local emergency number now.

**Status: pre-release (Development Status 2, Pre-Alpha).** See "Known limitations / UNVERIFIED" below.

## What it is not

- Not medical advice, not a diagnosis tool, not a medical device, and not approved or cleared by any regulator.
- Not for people under 18, and not for tracking another person's health.
- Not a cloud service: no sync, no telemetry, no accounts.
- Not a substitute for a clinician or for emergency services.

## Principles

- Local only. It runs on your machine and keeps its data there.
- The only network call the app makes by default is to the LLM endpoint you configure yourself (`LLM_BASE_URL`).
  Any search or lookup service is off until you turn it on, with a plain statement of what would be sent.
- Safety is code that runs before and after the model, using versioned rule files with their sources recorded
  (`src/vitalis/safety/data/SOURCES.md`). A prompt is not a safety control.
- Adults only (18+). No care of third parties in v1.

See `docs/PLAN.md` for the build plan and `docs/SAFETY.md` for the measured safety figures and their limits.

## Quick start

Requires Python 3.11 or newer (Linux is the tested platform).

```
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
vitalis doctor                       # environment check
vitalis serve                        # local web UI on 127.0.0.1 only
```

To use a model, set the endpoint of any OpenAI-compatible server (the key is read from the environment or a
mode-0600 env file and is never printed or logged):

```
export LLM_BASE_URL=http://127.0.0.1:8000/v1
vitalis doctor --llm
```

Optional: `pip install -e '.[voice]'` adds local speech-to-text; set `VITALIS_VOICE_MODEL_DIR` to a verified model
folder. A systemd user unit for the reminder daemon is in `packaging/`. Internet search is an optional adapter
that needs a separate `verified-search` package which is not part of this repository (see `docs/SEARCH.md`).

## Running the tests

```
scripts/check.sh      # ruff, mypy, secret scan, phi scan, then the non-live tests
scripts/test.sh -q    # tests only
```

Live-model, browser, desktop, voice, soak and contract tests are excluded by default (see `pyproject.toml`).
The scripts use the active virtualenv (or `./.venv`). Set `RUNNER` to wrap heavy commands, for example `RUNNER="nice -n 19" scripts/check.sh`. The suite is large (thousands of tests, including
hypothesis and red-team suites) and takes a while.

## Known limitations / UNVERIFIED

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
  positives) on one shared Qwen-class endpoint; the run folders are not shipped. Other models are untested.
- No real browser, microphone, Wayland or macOS session was used: the web UI and voice input are tested without
  them. Desktop notifications use a fake bus in tests.
- The real internet-search client was not run end to end in this repository.
- Several design thresholds (first-level activity cap, adaptation windows) are choices, not clinical values.
- Package name availability on PyPI and any trademark clearance are unchecked.

## Security

See `SECURITY.md`. Code adapted from the sibling Momentum project is listed in `REUSE.md`.

## License

MIT. See `LICENSE`.
