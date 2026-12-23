# Plan: Data Ingest Engine (local PoC)

Goal: learn how to build a state machine that uses an AI coding agent (OpenCode)
inside some steps, to turn raw CSV files into a data model and a pipeline.
Keep it as simple as possible. Everything runs in Docker.

The tool **builds code** (models, pipeline code). That code runs on other services
(Postgres, dbt, Airflow) and is saved to its own git repository.

---

## Decisions (agreed with the user, 2026-12-21)

- **Warehouse:** Postgres in Docker. Keep SQL simple, so a switch to Snowflake later is easy.
- **Modeling / pipeline tool:** dbt Core in place of Coalesce.
- **Orchestration:** Airflow, added in phase 3 (not before).
- **AI agent:** OpenCode, with an **Anthropic API key** for now (`ANTHROPIC_API_KEY` in `.env`,
  never committed). We do not use Microsoft Foundry.
- **Output of generated code:** a **local git repository** (no GitHub yet).
- **How the engine calls OpenCode** (2026-12-21): its own `opencode` container running
  `opencode serve` (pinned to 1.19.6). The engine calls its HTTP API. Only this container gets
  `ANTHROPIC_API_KEY`. The model is `anthropic/claude-sonnet-5-5`, set in `opencode/opencode.json`.
- **Where dbt runs** (2026-12-21): `dbt-core` 1.12 + `dbt-postgres` in the engine container.
  dbt Core is a command, not a server, and the checks run in the engine.
- **Two databases** (2026-12-22, user's choice): the engine's memory and the warehouse are two
  Postgres containers. `engine-db` holds `engine.runs` and `engine.run_events`; `warehouse` holds
  `raw` and `silver`. dbt and Airflow only see the warehouse. This also makes a later switch of the
  warehouse (for example to Snowflake) easier: the engine's state does not move.
- **Linear:** not needed. The web UI is the way in. The engine must not depend on Linear.
- **Web UI:** React (Vite). **Engine:** Python (FastAPI).

## What we found out (can it run locally?)

- **Snowflake:** no official local version. Options: LocalStack Snowflake emulator
  (Docker, needs a paid LocalStack token) or `fakesnow` (free Python library on DuckDB).
  We use Postgres now.
- **Coalesce:** cloud (SaaS) only. Cannot run locally. We use dbt Core.
- **Airflow:** runs fine locally with Docker Compose.
- **OpenCode:** open-source coding agent with a server mode (`opencode serve`) and an HTTP API.
  Checked on version 1.19.6: `POST /session?directory=...` makes a session, and
  `POST /session/{id}/message` sends the task and **returns when the agent is done** (synchronous).
  The newer `/api/session/{id}/prompt` only queues the task and needs an "experimental" wait
  endpoint, so we do not use it. The full API is at `http://<opencode>:4096/doc`.
- **OpenCode vs Claude Agent SDK vs a plain API call:** compared in
  [architecture/why-opencode.md](architecture/why-opencode.md). For now we keep OpenCode;
  compare again in phase 3 on a real multi-step task.

---

## The rules of the design

1. The **engine** (Python) decides the order of steps and keeps the state in Postgres.
2. A **step** does the work: code, the AI model, or a human.
3. A **check** (code) looks at the step's result. It checks the result, not the way it was made.
4. A step that fails is tried again, **at most 3 times**. Then the run stops and asks a human.
5. Waiting for a human is a normal step/status. Nothing is held in memory while waiting.
6. The model works **only inside a step**, and gets only that step's input. A code check always follows.
7. The **workflow** is picked by the task type (router).

---

## Phases

**Phase 3 is done** (branch `phase-3`). Next: phase 4 (optional), or the open questions below.

### Phase 1: CSV to Postgres raw, no model — DONE (commit f14dc8f)

Workflow `create_model`: `pick_file` → `profile_source` → `load_raw`.
Web UI, run state table, history log, 3-try limit, Retry/Cancel.
See [HOW-IT-WORKS.md](HOW-IT-WORKS.md).

### Phase 2: the AI model writes the data model and the code — DONE (branch `phase-2`)

Tested with a fake agent (the checks, comments, going back a step, `dbt parse`) and with real
Claude (`customers.csv`: contract, a comment round, approve, `dbt parse` passed).

New Docker service: `opencode` (OpenCode server). Config in one file: `opencode/opencode.json`.

New steps in `create_model`, after `load_raw`:

- **`write_contract`** (model): OpenCode gets the profile from `profile_source` and writes a
  contract file (YAML): table name, columns, types, primary key, nullable.
  Check (code): valid YAML; the columns are exactly the CSV columns; types are known;
  a primary key is set; and the contract fits the real data in `raw.<table>`
  (values can be cast, `nullable: false` columns have no empty values, the key is unique).
- **`approve_contract`** (human): works like a chat. The web UI shows the contract, a comment
  box with **Send**, and **Approve** / **Cancel run**. A comment sends the run back to
  `write_contract`, which gets all comments so far. (Decided 2026-12-21: no "Reject" button;
  the user found it unclear. A comment = a new round; Cancel = the real "no".)
- **`generate_code`** (model): OpenCode writes the dbt model for the silver table
  (raw text → typed columns) and dbt tests (`not_null`, `unique` on the key).
  Check (code): files exist; every contract column is in the SQL; `unique` + `not_null` tests
  on the key; `dbt parse` passes.

Generated files go to `output/<table>/` (git-ignored). That folder is a small dbt project.

The web page shows each step's result (click a finished step): profile table, raw data,
contract, comments, the agent's replies, the generated files, and the check result.

#### Phase 2: how the open questions were answered

- **OpenCode:** its own container, HTTP API (see Decisions).
- **dbt:** in the engine container (see Decisions).
- **Going back a step:** a human step has `back_to="write_contract"`. A comment sets `step_index`
  back to that step. Comments are saved as a list in `artifacts["approve_contract"]["comments"]`,
  and `write_contract` adds all of them (and the current contract) to the agent's task.
- **Human answers:** `answer()` knows `retry`, `cancel`, `approve`, `comment` (needs text).
- **docker-compose:** `env_file: .env` only on `opencode` (the engine never needs the key).
  `output/` is mounted in both `engine` and `opencode` at `/output`.
- **`.env`:** holds the credential. Never ask for the key in chat, never print it.
- **Temporary credential** (2026-12-21, user's choice): until the user sets up a proper key, use the
  `ant auth login` access token. `scripts/use-ant-token.sh` writes it to `.env` as
  `ANTHROPIC_AUTH_TOKEN`; `opencode.json` passes it as `authToken` (sent as `Authorization: Bearer`).
  Tested: with only the token set, OpenCode sends the Bearer header; with only the key set, it
  sends `x-api-key`. The token expires: run the script again, then Retry.

#### Phase 2: known limits and open questions (for later)

- **Column renames:** not possible yet. A comment like "rename is_active" cannot work, because the
  check needs the contract names to match the raw columns. Idea: an optional `source:` field per
  column; new names in snake_case. To discuss with the user.
- **Output folder per table, not per run:** a new run on the same table overwrites
  `output/<table>/` (and `raw.<table>`). Each run still keeps its own copy of the contract and
  code text in `engine.runs.artifacts`. The user is OK with this for now (2026-12-21).
  A per-run folder (`output/runs/<id>/<table>/`) was discussed and put aside.
- **Contract rules** (for example "amount >= 0"): in the first plan, not built.
- **Idea:** give the agent the last check message when a try fails, so the next try can fix it.

### Phase 3: run the pipeline and publish — DONE (branch `phase-3`)

- **`run_pipeline`** — DONE: dbt builds `silver.<table>` from `raw.<table>`.
  Check: `dbt build` passes (tests too), every model and test is `success`/`pass` in
  `run_results.json`, the silver table has as many rows as raw, and its column types match the contract.
- **`publish`** — DONE: commits `output/<table>/` (without `target/`, `logs/`) to a separate local
  git repo, `generated-repo/` (mounted as `/repo`, engine only). One branch per run,
  `run-<id>-<table>`, made from `main`: a pretend PR. Check: the branch points at the commit, the
  commit has the files, and its `contract.yml` is the approved one.
- **Airflow** — DONE: container `airflow` (3.4.1, `airflow standalone`), port 8080, DAG
  `build_silver`: daily, `git archive main` from `generated-repo/` (read-only mount), then
  `dbt build` per table folder. dbt is in its own venv in the Airflow image.

Tested (2026-12-22) on a copy of the real Claude run for `customers.csv`: both steps passed.
Also tested a failing dbt test (a duplicate key in `raw.customers`): 3 failed tries, the question,
fix, Retry, done. Airflow tested with an empty `main` (passes, says "no tables"), then after a merge
of `run-18-customers` (rebuilt `silver.customers`, 8/8 passed; the unmerged `run-19` was not used).

#### Phase 3: decisions made while building (can change)

- **git is in the engine image** (Debian package). The engine runs git as root on a folder your
  user owns, so every git command passes `-c safe.directory=/repo`.
- **No human step before `publish`.** You already approved the contract, and `dbt build` checks the
  code. The branch is the "PR": nothing is merged into `main` by the engine.
- **The repo's `main` only gets what you merge.** Merging a branch = approving the PR.
- **Airflow builds only merged code** (decided 2026-12-22, user's choice): `git archive main`,
  never the branches or `output/`.
- **Airflow is simple on purpose:** one container, SQLite for Airflow's own state, no login.
  The DAG starts paused (Airflow's default).

#### Phase 3: known limits and ideas (for later)

- **Two places build silver:** the engine (`run_pipeline`) and Airflow both run `dbt build` into
  the same `silver` schema. A run that is not merged still changes `silver.<table>` until Airflow
  builds it again from `main`. Idea: the engine builds into a test schema (for example `silver_run_<id>`).
- **One task for all tables:** one failing table makes the whole task red. Idea: one task per table
  (Airflow dynamic task mapping).
- **raw is not reloaded by Airflow:** it rebuilds silver from the raw table that the last engine run
  loaded. New CSV data needs a new engine run (or a future `incremental_load` workflow).

### Phase 4 (optional)

- Try `fakesnow` or LocalStack Snowflake as a second target.
- New workflows: `update_model` (CSV gets new columns), `incremental_load` (only new rows),
  `full_reload` (rebuild raw → silver).
- Skills: keep them as `SKILL.md` files in a skills repo that the agent reads from disk.
  *(Check where OpenCode expects skill files.)*

