# The ecosystem: Momentum, Vitalis, Project Wellbeing and Jarvis

Three small apps that run on your own computer, with your own model, plus Jarvis, an optional personal assistant
([Linux](https://github.com/chandraprvkvsh/jarvis-personal-assistant-linux),
[macOS](https://github.com/chandraprvkvsh/jarvis-personal-assistant-macos)).

| App | What it is for | Address | Data |
| --- | --- | --- | --- |
| Momentum | notes to goals, tasks and reminders that you confirm | `http://127.0.0.1:8765` | SQLite, `~/.local/share/momentum/app.db` |
| Vitalis | a personal health record (not medical advice) | `http://127.0.0.1:8766` | SQLite, `~/.local/share/vitalis/app.db` |
| Project Wellbeing | cited web research for everyday decisions (not professional advice) | `http://localhost:3000` | PostgreSQL in Docker |

## How they connect

```mermaid
flowchart TD
    you([You, in a browser])
    j[Jarvis: optional]
    m[Momentum :8765]
    v[Vitalis :8766]
    w[Project Wellbeing :3000]
    model[(Your OpenAI-compatible model server)]
    web[(Public search engines)]
    you --> m
    you --> v
    you --> w
    j -.-> m
    j -.-> v
    j -.-> w
    m --> model
    v --> model
    w --> model
    w --> web
```

Solid lines need only the apps. Dotted lines need Jarvis. Each of the three apps keeps its own data and works on its own.

## Set up from zero (Linux)

Linux is the tested platform for Momentum and Vitalis. Each step is separate: you can install only the apps you want.

### 1. Install the tools

- Python 3.11 or newer, with `venv` (needed for Momentum and Vitalis only).
- Git, to get the code.
- Docker with the Compose plugin (Project Wellbeing only).

### 2. Start a model server

Use any server with an OpenAI-compatible API. One common choice is [Ollama](https://ollama.com): install it, then pull
a model you choose. Its API base is `http://127.0.0.1:11434/v1`. Project Wellbeing also needs the model to support
tools and structured JSON. Momentum and Vitalis start without a model, but cannot turn notes into proposals.

### 3. Get the code

Put the three repositories side by side, in folders named `momentum`, `vitalis` and `project-wellbeing`. Run the
commands below from the folder that holds them.

### 4. Momentum

```sh
cd momentum
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
export LLM_BASE_URL=http://127.0.0.1:11434/v1
export LLM_MODEL=your-model-id
momentum doctor
momentum serve --port 8765
```

Open `http://127.0.0.1:8765`. Leave this terminal running.

### 5. Vitalis (in a new terminal)

```sh
cd vitalis
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
export LLM_BASE_URL=http://127.0.0.1:11434/v1
export LLM_MODEL=your-model-id
vitalis doctor
vitalis serve --port 8766
```

Open `http://127.0.0.1:8766`.

### 6. Project Wellbeing (in a new terminal)

```sh
cd project-wellbeing
cp .env.example .env
```

Edit `.env`. Set `PW_DB_PASSWORD` to a long random value (letters and digits, for example from `openssl rand -hex 24`).
Then set the model:

```dotenv
AI_PROVIDER=ollama
OLLAMA_MODEL=your-model-id
OLLAMA_BASE_URL=http://host.docker.internal:11434
```

```sh
docker compose up -d --build
```

Open `http://localhost:3000` and press **Test connection**.

On Linux, the container cannot reach a model server that listens only on `127.0.0.1`. Either make Ollama listen on a
private, firewalled address that Docker can reach (never a public one), or run the web app on the host: see
"Production host runtime" in the Project Wellbeing README.

For another OpenAI-compatible server, use `AI_PROVIDER=remote` with `REMOTE_BASE_URL`, `REMOTE_MODEL` and
`REMOTE_API_KEY`. Plain HTTP is allowed only for local host names.

### 7. Check

```sh
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8766/
curl -s http://localhost:3000/api/health
```

Expect `200`, `200` and `"status":"ok"`.

### Stop

Press Ctrl+C in the Momentum and Vitalis terminals. For Wellbeing run `docker compose stop` (your data is kept).

## Privacy

All three keep data on your computer. If your model server is remote, your text is sent to it. Project Wellbeing also
sends search queries to public search engines unless you set `WEB_SEARCH_ENABLED=false`.

## Connecting your own assistant

Each app's README describes its ports, rules and endpoints. For Vitalis, see
[Connect from your own script](../README.md#connect-from-your-own-script).

## What was checked

UNVERIFIED as a whole: these steps have not been run end to end on a fresh computer with a live model.
