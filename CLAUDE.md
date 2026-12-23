# Data Ingest Engine

A learning PoC: a Python state machine that turns CSV files from a landing folder into
Postgres tables, a data model and pipeline code, step by step. Some steps will use the
OpenCode agent with Claude.

These two files are loaded with this one (the `@` imports them):

- Plan, decisions, phases and open questions (says which phase is next): @docs/PLAN.md
- How the current code works: @docs/HOW-IT-WORKS.md

Architecture diagrams (C4, Mermaid): `docs/architecture/`. Update them when containers, modules or calls change.

## How the user wants it

- **Simple English** everywhere: code comments, docs, and answers. Short sentences.
- Code must be **easy to read**, with comments that explain *what* and *why*.
  The user is learning from this code.
- Keep it **as simple as possible**. No extra layers, frameworks or features nobody asked for.
- **Everything runs in Docker** (`docker compose up -d --build`).
- Update `docs/HOW-IT-WORKS.md` and `docs/PLAN.md` when behaviour or plans change.

## Design rules (do not break these)

- The engine keeps all state in Postgres (`engine.runs`, in the `engine-db` container). Nothing is kept in Python memory between calls.
- Two databases, kept apart: `engine-db` is the engine's memory, `warehouse` is the data (`raw`, `silver`). Never put data in `engine-db` or run state in `warehouse`.
- `advance()` does exactly one step try: read state → run → check → write state.
- Every code or model step has a `run` and a `check`. The check is code and looks at the **result**, not the method.
  A human step (`who="human"`) has neither: the human's answer (Approve, or a comment for a new version) is the check.
- Max 3 tries per step, then status `waiting_for_human` with a question.
- The AI model is called **only inside a step**, gets only that step's input, and its output is always checked by code.
- The engine never calls the model directly; only OpenCode does. The model is Claude via the Anthropic API
  (not Microsoft Foundry). Keep the model config in one file: `opencode/opencode.json`.
- Workflows are lists of steps in `engine/app/workflows.py`. New behaviour = new step or new workflow.

## Layout

- `engine/app/`: Python engine (FastAPI). `workflows.py`, `steps.py`, `engine.py`, `state.py`, `db.py`, `main.py`, `opencode.py`, `knowledge.py`, `vectors.py`
- `opencode/`: the OpenCode server image and its config `opencode.json` (model + agent permissions)
- `output/`: generated files, one folder per table (git-ignored)
- `web/src/`: React UI (Vite). `App.jsx`, `api.js`
- `landing/`: CSV files to ingest (mounted read-only into the engine)
- `airflow/`: the Airflow image and `dags/build_silver.py` (builds what is merged into main)
- `generated-repo/`: separate local git repo for generated code, one branch per run (git-ignored)
- `context-api/app/`: Context API (FastAPI + MCP). `main.py`, `tools.py`
- `skills/`: skill `.md` files and `entities.yml` (mounted read-only into context-api)

## Local addresses

- Web UI: http://localhost:5173
- Engine API docs: http://localhost:8000/docs
- Airflow: http://localhost:8080 (no login, local only)
- Context API docs: http://localhost:9000/docs
- Neo4j browser: http://localhost:7474 (no login)
- Qdrant dashboard: http://localhost:6333/dashboard
- Postgres warehouse (data: `raw`, `silver`): `localhost:5433` (not 5432: another container on this machine uses 5432), user/password `engine`, db `warehouse`
- Postgres engine-db (run state: `engine.runs`): `localhost:5434`, user/password `engine`, db `engine`

## Secrets

`ANTHROPIC_API_KEY` goes in `.env` (git-ignored). Never commit keys.
Temporary option until the user has a key: `ANTHROPIC_AUTH_TOKEN` (a short-lived `ant auth login` token),
written to `.env` by `scripts/use-ant-token.sh`. `opencode.json` reads both; set only one.
Never print or read the values; check only their length.
