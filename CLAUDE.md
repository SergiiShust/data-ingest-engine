# Data Ingest Engine

A learning PoC: a Python state machine that turns CSV files from a landing folder into
Postgres tables, a data model and pipeline code, step by step. Some steps will use the
OpenCode agent with Claude.

These two files are loaded with this one (the `@` imports them):

- Plan, decisions, phases and open questions (says which phase is next): @docs/PLAN.md
- How the current code works: @docs/HOW-IT-WORKS.md

## How the user wants it

- **Simple English** everywhere: code comments, docs, and answers. Short sentences.
- Code must be **easy to read**, with comments that explain *what* and *why*.
  The user is learning from this code.
- Keep it **as simple as possible**. No extra layers, frameworks or features nobody asked for.
- **Everything runs in Docker** (`docker compose up -d --build`).
- Update `docs/HOW-IT-WORKS.md` and `docs/PLAN.md` when behaviour or plans change.

## Design rules (do not break these)

- The engine keeps all state in Postgres (`engine.runs`). Nothing is kept in Python memory between calls.
- `advance()` does exactly one step try: read state → run → check → write state.
- Every step has a `run` and a `check`. The check is code and looks at the **result**, not the method.
- Max 3 tries per step, then status `waiting_for_human` with a question.
- The AI model is called **only inside a step**, gets only that step's input, and its output is always checked by code.
- The engine never calls the model directly; only OpenCode does. The model is Claude via the Anthropic API
  (not Microsoft Foundry). Keep the model config in one file: `opencode/opencode.json`.
- Workflows are lists of steps in `engine/app/workflows.py`. New behaviour = new step or new workflow.

## Layout

- `engine/app/`: Python engine (FastAPI). `workflows.py`, `steps.py`, `engine.py`, `state.py`, `db.py`, `main.py`
- `web/src/`: React UI (Vite). `App.jsx`, `api.js`
- `landing/`: CSV files to ingest (mounted read-only into the engine)

## Local addresses

- Web UI: http://localhost:5173
- Engine API docs: http://localhost:8000/docs
- Postgres: `localhost:5433` (not 5432: another container on this machine uses 5432), user/password `engine`, db `warehouse`

## Secrets

`ANTHROPIC_API_KEY` goes in `.env` (git-ignored). Never commit keys.
