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
  never committed). Later: Claude in Microsoft Foundry (see below).
- **Output of generated code:** a **local git repository** (no GitHub yet).
- **Linear:** not needed. The web UI is the way in. The engine must not depend on Linear.
- **Web UI:** React (Vite). **Engine:** Python (FastAPI).

## What we found out (can it run locally?)

- **Snowflake:** no official local version. Options: LocalStack Snowflake emulator
  (Docker, needs a paid LocalStack token) or `fakesnow` (free Python library on DuckDB).
  We use Postgres now.
- **Coalesce:** cloud (SaaS) only. Cannot run locally. We use dbt Core.
- **Airflow:** runs fine locally with Docker Compose.
- **OpenCode:** open-source coding agent with a server mode (`opencode serve`) and an HTTP API,
  so the engine can call it from a step. *(Check the exact API when we build phase 2.)*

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

### Phase 1: CSV to Postgres raw, no model — DONE (commit f14dc8f)

Workflow `create_model`: `pick_file` → `profile_source` → `load_raw`.
Web UI, run state table, history log, 3-try limit, Retry/Cancel.
See [HOW-IT-WORKS.md](HOW-IT-WORKS.md).

### Phase 2: the AI model writes the data model and the code

New Docker service: `opencode` (OpenCode server). Config in one file: `opencode/opencode.json`.

New steps in `create_model`, after `load_raw`:

- **`write_contract`** (model): OpenCode gets the profile from `profile_source` and writes a
  contract file (YAML): table name, columns, types, primary key, nullable, simple rules.
  Check (code): valid YAML; every CSV column is in the contract; types are known; a primary key is set.
- **`approve_contract`** (human): the web UI shows the contract with Approve / Reject.
  Reject with a comment sends it back to `write_contract`.
- **`generate_code`** (model): OpenCode writes the dbt model for the silver table
  (raw text → typed columns) and dbt tests (`not_null`, `unique` on the key).
  Check (code): files exist; `dbt parse` passes.

Generated files go to a workspace folder (for example `output/<table>/`), outside this repo's code.

### Phase 3: run the pipeline and publish

- **`run_pipeline`**: dbt builds `silver.<table>` from `raw.<table>`. Check: `dbt build` passes (tests too).
- **`publish`**: commit the generated code to a separate local git repo (a pretend PR).
- Add Airflow (Docker) with a DAG that runs dbt.

### Phase 4 (optional)

- Try `fakesnow` or LocalStack Snowflake as a second target.
- New workflows: `update_model` (CSV gets new columns), `incremental_load` (only new rows),
  `full_reload` (rebuild raw → silver).
- Skills: keep them as `SKILL.md` files in a skills repo that the agent reads from disk.
  *(Check where OpenCode expects skill files.)*

---

## Later: switch from the Anthropic API to Claude in Microsoft Foundry

- Foundry serves Claude with the same Messages API at
  `https://{resource}.services.ai.azure.com/anthropic/v1`.
- It accepts the `x-api-key` header (or `api-key`, or an Entra ID token), so requests look the same.
- The model name is the Foundry **deployment name** (by default the model id, for example `claude-sonnet-5-5`).
- The change is **only config**: in `opencode/opencode.json`, point the Anthropic provider's
  base URL to Foundry and use the Foundry key from `.env`. The engine code does not change,
  because only OpenCode talks to the model. *(Check the exact OpenCode setting name.)*
- Not on Foundry: Batches API. Not on "Hosted on Azure": the API-side Agent Skills and Files API.
  We don't use them: our skills are local files, which work with any endpoint.
- Needed from Azure: a Foundry resource name, one Claude deployment, and its key (or Entra ID login).
- Docs: https://platform.claude.com/docs/en/build-with-claude/claude-in-microsoft-foundry
