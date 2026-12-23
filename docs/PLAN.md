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

**Phase 3 is done** (branch `phase-3`). **Phase 5 is next** (Data Knowledge Context Platform).
Phase 4 is optional and can be done later.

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

### Phase 4 (optional, unchanged)

- Try `fakesnow` or LocalStack Snowflake as a second target.
- New workflows: `update_model` (CSV gets new columns), `incremental_load` (only new rows),
  `full_reload` (rebuild raw → silver).

### Phase 5: Data Knowledge Context Platform

The engine so far is a **feeder**: CSV → raw → silver → git. Phase 5 turns it into a platform
that also **knows** what the data is. Any human or AI agent can ask one endpoint and get an
answer about the tables, their columns, how they relate, and where data is missing.

The current engine stays. Six new building blocks sit on top of it.

#### Phase 5 decisions (agreed with the user, 2026-12-22)

- **Knowledge graph:** Neo4j in Docker (not plain Postgres tables, not RDF/Fuseki).
  A proper graph database to learn graph concepts: nodes, edges, Cypher queries, traversal.
- **Vector database:** Qdrant in Docker (not pgvector). A standalone vector DB to learn
  vector search concepts: collections, points, payloads, embeddings, distance metrics.
  pgvector can run in Docker, but it hides vector-DB thinking behind Postgres SQL.
  At our small scale neither one wins on performance, so we pick the one that teaches more.
- **Context API:** an MCP server (Model Context Protocol). Python SDK, Streamable HTTP transport.
  One endpoint: a human asks via the web UI, another agent asks via MCP (agent-to-tool).
  MCP does not define agent-to-agent messaging; the other agent is an MCP client calling our
  server's tools. That is enough.
- **Skills:** `.md` files on disk, in `skills/`. The context API reads and uses them.
  First skill: `gap_analysis` (what data should exist but doesn't).
- **Medallion extended:** raw → silver → gold → diamond. Each layer is documented in info cards
  and in the knowledge graph. Gold and diamond layers need new workflows (later); the metadata
  infrastructure to describe them is built now.
- **Embeddings:** the Anthropic API (Claude) for embedding text. The engine already has the key
  via the `opencode` service; the new `context-api` service also gets `env_file: .env`.

#### Phase 5 building blocks

| # | Block | What it does | New service? | Tech |
|---|-------|-------------|-------------|------|
| 1 | **Metadata harvester** | New engine step after `publish`. Reads the contract + profile and writes `info_card.yml` per table. | No | Python, writes files + artifacts |
| 2 | **Knowledge graph** | New engine step. Creates nodes (entities, tables, columns, layers) and edges (derives_from, has_column, maps_to) in Neo4j. | **Yes: `neo4j`** | Neo4j in Docker, `neo4j` Python driver |
| 3 | **Vector index** | New engine step. Embeds info cards + schema descriptions into Qdrant. | **Yes: `qdrant`** | Qdrant in Docker, `qdrant-client` Python SDK |
| 4 | **Context API** | MCP server. Tools: `search_catalog`, `get_lineage`, `ask_about_table`. Queries Neo4j + Qdrant. | **Yes: `context-api`** | Python, MCP SDK, Streamable HTTP |
| 5 | **Skills library** | `.md` files in `skills/`. The context API reads them and can invoke them. | No | Markdown files on disk |
| 6 | **Medallion extended** | Layers raw/silver/gold/diamond, each documented in info cards and knowledge graph nodes. | No | Convention + metadata |

#### Phase 5 new steps in `create_model`

The existing 8 steps stay. Three new steps are added after `publish`:

| # | Step | Who | What |
|---|------|-----|------|
| 9 | `harvest_metadata` | code | Read the contract + profile + publish result. Write `info_card.yml` to `output/<table>/`. |
| 10 | `build_knowledge` | code | Create/update nodes and edges in Neo4j for this table, its columns, and their entity mappings. |
| 11 | `build_vectors` | code | Embed the info card + schema descriptions into Qdrant. |

All three steps have code checks. No AI model needed: the info card is built from data we
already have (the contract, the profile, the publish result).

#### Phase 5 new Docker services

Three new containers join the six we already have:

| Service | Image | Port | What it does |
|---------|-------|------|-------------|
| `neo4j` | `neo4j:5-community` | `7474` (browser), `7687` (bolt) | Knowledge graph: nodes + edges |
| `qdrant` | `qdrant/qdrant:latest` | `6333` (HTTP), `6334` (gRPC) | Vector search: embedded info cards |
| `context-api` | custom (Python) | `9000` | MCP server: the single door |

#### Phase 5 the info card

One YAML file per table, written by `harvest_metadata` to `output/<table>/info_card.yml`:

```yaml
table: customers
description: One row per retail customer.
intent: Track customer identity and contact info for the business.
source: landing/customers.csv
layer: silver
freshness: on-demand (engine run)
primary_key: customer_id
entity: customer
related_tables: []
columns:
  - name: customer_id
    type: integer
    nullable: false
    entity_attribute: customer.id
    description: Unique identifier for the customer.
  - name: email
    type: text
    nullable: true
    entity_attribute: customer.email
    description: Primary contact email address.
```

The entity mapping starts simple: table name → entity name, column → entity.attribute.
A finite set of business entities (for the user's domain: repair_order, appointment, vehicle,
customer, estimate, part, technician, center) is defined in `skills/entities.yml`.

#### Phase 5 the knowledge graph (Neo4j)

Nodes and their labels:

- `(:Entity {name, description})` — a business concept (Customer, Vehicle, RepairOrder)
- `(:Table {name, layer, source, freshness})` — a data table (raw.customers, silver.customers)
- `(:Column {name, type, nullable, description})` — a column in a table
- `(:Layer {name, description, standards})` — a medallion layer (raw, silver, gold, diamond)

Edges:

- `(:Table)-[:IN_LAYER]->(:Layer)` — the table belongs to this layer
- `(:Table)-[:HAS_COLUMN]->(:Column)` — the table has this column
- `(:Column)-[:MAPS_TO]->(:Entity)` — the column represents this entity attribute
- `(:Table)-[:DERIVES_FROM]->(:Table)` — silver.customers derives from raw.customers
- `(:Column)-[:SAME_AS]->(:Column)` — same data in a different table (lineage)
- `(:Column)-[:REFERENCES]->(:Column)` — a foreign key or business link

#### Phase 5 the context API (MCP tools)

The MCP server exposes these tools:

- **`search_catalog(query)`** — vector search over info cards. "Where is vehicle repair cost?"
  Returns the most relevant tables and columns.
- **`get_lineage(table)`** — graph traversal. "Where does silver.customers come from?"
  Returns the chain: landing file → raw table → silver table.
- **`ask_about_table(table)`** — returns the full info card, the graph neighborhood,
  and the entity mapping.
- **`run_skill(skill_name, params)`** — reads a skill `.md` file and executes it.
  First skill: `gap_analysis`.

#### Phase 5 the skills library

Each skill is a `.md` file in `skills/`. The file describes what the skill does, its inputs,
and its logic. The context API reads it and executes it (plain code, not AI).

First skill: `gap_analysis.md`

- **Input:** a list of expected tables (or entities) and where they should come from.
- **Output:** a report of what exists (in the knowledge graph) and what is missing.
- Example: "These 5 tables should exist in silver. 3 do, 2 don't. Here's the gap."

#### Phase 5 build order

1. **Docker services** — add Qdrant, Neo4j, context-api to `docker-compose.yml`.
2. **Metadata harvester** — the new step, writes info cards. No new services needed to test it.
3. **Knowledge graph** — `build_knowledge` step, writes to Neo4j.
4. **Vector index** — `build_vectors` step, writes to Qdrant.
5. **Context API** — the MCP server, reads from Neo4j + Qdrant.
6. **Skills library** — `gap_analysis` as the first skill.
7. **Docs** — update architecture diagrams and HOW-IT-WORKS.md.

Each block is useful on its own. We can test after each one.

