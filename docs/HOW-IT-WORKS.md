# How the Data Ingest Engine works

This document explains what the app does, step by step, in simple words.

- **Phase 1:** a CSV file goes into Postgres. Plain code, no AI model.
- **Phase 2:** an AI coding agent (OpenCode, with Claude) writes a **contract** for the table.
  You approve it. Then the agent writes **dbt code** for a typed table. Code checks every result.
- **Phase 3:** dbt **builds** the typed table (`silver.<table>`) and runs the tests.
  Then the engine **commits** the code to a separate local git repository. Plain code, no AI model.

  **Airflow** rebuilds the silver tables every day, from the code you merged into `main`.

- **Phase 5:** the engine also writes **metadata** (an info card per table), builds a
  **knowledge graph** in Neo4j (entities, tables, columns, how they relate), and stores
  **vector embeddings** in Qdrant (for semantic search). A **Context API** (MCP server)
  is the single door: a human or another agent asks, and it answers from the graph + vectors.

Phases 1-3 are done. Phase 5 is in progress.

Architecture diagrams (C4 model: context, containers, engine components) and why we use OpenCode:
[docs/architecture/](architecture/README.md).

---

## 1. The big idea

We want to take a CSV file and load it into a database.
We do it with a **state machine**:

- The work is split into small **steps**.
- After each step, a **check** looks at the result and says "good" or "not good".
- The engine writes down **where it is** in a database table after every step.
- If a step fails 3 times, the engine **stops and asks a human**.

Why this way?

- The engine never "forgets" where it is, because the state is in the database, not in memory.
- It cannot loop forever, because of the 3-try limit.
- Rules live in code (the checks), so you change them with a normal pull request.
- The check looks at the **result**, not at **how** it was made. So later a step can be
  done by code, by an AI model, or by a person, and the same check still works.

---

## 2. The parts (Docker services)

Everything runs in Docker. `docker-compose.yml` starts 9 services:

| Service    | What it is                                | Address                        |
|------------|-------------------------------------------|--------------------------------|
| `warehouse` | Postgres: the **data** (`raw`, `silver`) | `localhost:5433`               |
| `engine-db` | Postgres: the **engine's memory** (`engine.runs`) | `localhost:5434`        |
| `engine`   | Python state machine + API (+ dbt)        | http://localhost:8000/docs     |
| `web`      | React web page                            | http://localhost:5173          |
| `opencode` | The AI coding agent, as an HTTP server    | only inside Docker: `http://opencode:4096` |
| `airflow`  | Runs the merged dbt code every day (phase 3) | http://localhost:8080 (no login) |
| `neo4j`    | Knowledge graph (phase 5)                 | http://localhost:7474 (browser), bolt :7687 |
| `qdrant`   | Vector search (phase 5)                   | http://localhost:6333/dashboard |
| `context-api` | The single door to the data catalog (phase 5) | http://localhost:9000/docs |

And four folders:

- `landing/`: the **landing zone**. Put CSV files here. The engine can read them,
  but it cannot change them (the folder is mounted read-only).
- `output/`: the **generated files**, one folder per table (for example `output/customers/`).
  Both the engine and OpenCode see it as `/output`. It is not part of this git repo.
  A new run on the same table **overwrites** its folder. Each run still keeps its own copy of
  the contract and code text in the database (`artifacts`), so the web page shows the right
  version for every run. You can delete `output/` any time.
- `generated-repo/`: a **separate git repository** for the generated code (phase 3).
  The engine writes it (as `/repo`); Airflow only reads `main`. Each run gets its own branch. It is not part of this
  git repo; it has its own history. The engine makes it the first time it needs it.
- `skills/`: **skill files** (phase 5). `.md` files that describe what each skill does.
  The Context API reads them. First skill: `gap_analysis`.

How they talk to each other:

```
                                      run state
                                    ┌──────────────> engine-db
                                    │
Browser ──> web (React) ──/api/...──> engine (Python) ────────────────────> warehouse
                                       │  │  │  │  │                      (raw + silver)
                                       │  │  │  │  └── reads CSV files from landing/   ▲
                                       │  │  │  │                                       │ dbt build, daily
                                       │  │  │  └── git commit ──> generated-repo/ ──> airflow
                                       │  │  │                     (branch per run)  (reads main only)
                                       │  │  │
                                       │  │  └──HTTP──> opencode ──> Claude (Anthropic API)
                                       │  │                │
                                       │  │                └── writes files to output/<table>/
                                       │  │
                                       │  ├── writes nodes + edges ──> neo4j (knowledge graph)
                                       │  │                               ▲
                                       │  └── embeds info cards ──> qdrant (vector search)
                                       │                               ▲
                                       │                               │
Human or agent ──> context-api ────────┘── reads skills/ (.md files)
                   (MCP server, the single door)

Browser ──> airflow UI (http://localhost:8080)
Browser ──> neo4j browser (http://localhost:7474)
Browser ──> qdrant dashboard (http://localhost:6333/dashboard)
```

The web page never talks to the databases. It only calls the engine API.

The full container diagram, with every arrow and its protocol: [architecture/2-containers.md](architecture/2-containers.md).

**Only `opencode` talks to the model.** It is the only container that gets
`ANTHROPIC_API_KEY` (from `.env`). The engine never calls the model itself.

Two ways to give OpenCode access (set only one in `.env`):

- `ANTHROPIC_API_KEY`: a Developer API key from the Claude Console. The normal way.
- `ANTHROPIC_AUTH_TOKEN`: a **temporary** token from your `ant auth login` sign-in.
  Run `sh scripts/use-ant-token.sh` to put it in `.env` and restart OpenCode.
  The token expires after a while. Then a model step fails with an auth error:
  run the script again and press **Retry**.

`opencode/opencode.json` reads both (`apiKey` and `authToken`). An empty one is ignored.

---

## 3. The databases

There are **two** Postgres databases, each in its own container. They are kept apart on purpose:
the engine's memory is not data. The warehouse holds only data, so it could later be a different
database (for example Snowflake) without touching the engine.

| Container   | Database    | Schemas            | Who uses it                 | From your Mac    |
|-------------|-------------|--------------------|-----------------------------|------------------|
| `engine-db` | `engine`    | `engine`           | only the engine (`state.py`) | `localhost:5434` |
| `warehouse` | `warehouse` | `raw`, `silver`    | the engine's steps, dbt, Airflow | `localhost:5433` |

User and password are `engine` / `engine` for both (local only).
In the code: `connect_engine_db()` and `connect_warehouse()` in `engine/app/db.py`.

### `engine-db`, schema `engine`: the engine's memory

**`engine.runs`**: one row = one run (one workflow for one file).

| Column       | Meaning                                                        |
|--------------|----------------------------------------------------------------|
| `id`         | Run number                                                     |
| `workflow`   | Which list of steps to use, for example `create_model`        |
| `file_name`  | The CSV file in `landing/`                                     |
| `step_index` | Which step runs next. 0 = the first step                       |
| `attempts`   | How many times the current step has failed                    |
| `status`     | `running`, `waiting_for_human`, `done` or `cancelled`          |
| `question`   | The question for the human, when the run is stuck             |
| `artifacts`  | Results of all finished steps (JSON), saved by step name       |

**`engine.run_events`**: a history log. One row for every step try: which step,
which try, passed or failed, and a short message. Only for people to read.
The engine does not use it to decide anything.

### `warehouse`, schema `raw`: the loaded data

One table per CSV file, for example `raw.customers`.

- Every column is `TEXT`. In the raw layer we keep values **exactly** as they came.
- Empty values become `NULL`.
- Two extra columns: `_source_file` (which file the row came from) and
  `_loaded_at` (when it was loaded).

### `warehouse`, schema `silver`: the typed data

One table per CSV file, for example `silver.customers`, built by dbt (step 7).
Numbers are numbers, dates are dates, as the contract says. dbt makes this schema itself.

---

## 4. A run, from start to end

### 4.1 Start a run

You pick a workflow and a file in the web page and press **Start run**.
The engine adds a row to `engine.runs`:
`step_index = 0`, `attempts = 0`, `status = running`.
Nothing else happens yet.

### 4.2 One step: `advance()`

Each press of **Next step** calls `advance()` once (in `engine/app/engine.py`).
It always does the same 4 things:

```
1. READ   load the run's row from engine.runs
2. RUN    run the current step
3. CHECK  run the step's check on the result
4. WRITE  save the new state back to engine.runs
```

Then it stops. The next call starts again from "READ".

What happens after the check:

```
check passed?
├── yes → save the result in artifacts
│         step_index + 1, attempts = 0
│         no more steps? → status = done
│
└── no  → attempts + 1
          attempts < 3? → stay on this step, try again next time
          attempts = 3? → status = waiting_for_human, write a question
```

If a step **crashes** (a Python error), it counts as a failed try. The engine itself
does not crash.

**Run to the end** just calls `advance()` again and again, until the status is not
`running` anymore.

### 4.3 When a human is needed

When the status is `waiting_for_human`, the engine does nothing. It just waits.
Nothing is kept in memory while it waits, so you can even restart Docker.

There are two reasons to wait for a human:

**A. A step failed 3 times.** The web page shows the question and two buttons:

- **Retry**: you fixed the problem (for example, you fixed the CSV file).
  The status goes back to `running`, and the step gets 3 new tries.
- **Cancel**: the status becomes `cancelled`. The run is finished.

**B. The run reached a human step** (`approve_contract`). A human step has no code to run.
`advance()` only sets `status = waiting_for_human` and writes the step's question.
It works like a chat. The web page shows your earlier comments, the agent's last answer
(what it changed, or why it did not do what you asked), the contract, a comment box,
and these buttons:

- **Send** (your comment): the run **goes back** to the step in `back_to` (`write_contract`).
  Your comment is added to a list in `artifacts["approve_contract"]["comments"]`.
  `write_contract` gives the agent **all** your comments (oldest first) and the current contract.
  The agent writes a new version, the check looks at it, and you are asked again.
  You can send as many comments as you like. The page does all of this with one click.
- **Approve**: the contract is good. `approved` becomes `true`, and the run goes on to the
  next step. Approve is off while the comment box has text you did not send,
  so a comment is never lost.
- **Cancel run**: as above. This is the real "no": the run stops.

For a human step, **your answer is the check**.

---

## 5. The steps of `create_model`

All steps are in `engine/app/steps.py`. The order is in `engine/app/workflows.py`.

| # | Step               | Who    | Phase |
|---|--------------------|--------|-------|
| 1 | `pick_file`        | code   | 1     |
| 2 | `profile_source`   | code   | 1     |
| 3 | `load_raw`         | code   | 1     |
| 4 | `write_contract`   | model  | 2     |
| 5 | `approve_contract` | human  | 2     |
| 6 | `generate_code`    | model  | 2     |
| 7 | `run_pipeline`     | code   | 3     |
| 8 | `harvest_metadata` | code   | 5     |
| 9 | `publish`          | code   | 3     |
| 10 | `build_knowledge` | code   | 5     |
| 11 | `build_vectors`   | code   | 5     |

### Step 1: `pick_file`

- **Does:** finds the file in `landing/` and notes its path and size.
- **Checks:** the file exists, ends with `.csv`, and is not empty.

### Step 2: `profile_source`

- **Does:** reads the CSV and describes it:
  - the table name, from the file name (`customers.csv` → `customers`)
  - each column: original name, a clean SQL name (`Customer ID` → `customer_id`),
    a guessed type, how many values are empty, one example value
  - the number of rows
  - the line numbers of "bad" rows (rows with too many or too few values)
- **How types are guessed:** for each column, try these types in order, and take the
  first one that fits **all** non-empty values:
  `boolean` → `integer` → `numeric` → `date` → `timestamp` → else `text`.
- **Checks:** there are columns, no column name is empty or repeated,
  there is at least one row, and there are no bad rows.

### Step 3: `load_raw`

- **Does:** drops the old `raw.<table>` (if there is one), creates it again with all
  columns as `TEXT`, and loads all rows with Postgres `COPY` (the fast way to load data).
- **Checks:** counts the rows **in the database table** and compares with the row count
  from step 2. We do not trust the step's own number. We look at the real result.

### How a model step works

A model step does not call the model itself. It gives **OpenCode** a task in plain words
(see `engine/app/opencode.py`):

1. `POST /session?directory=/output/<table>`: a new, empty session in the table's folder.
   A new session every time, so the agent sees **only this step's input**.
2. `POST /session/<id>/message` with the task. OpenCode calls Claude, Claude reads and writes
   files in the folder, and the call returns when the agent is done (it can take a minute or two).

Then the step reads the files, and the **check (plain code)** decides if they are good.
Before it starts, the step deletes the agent's old files, so the check never sees an old file
by mistake.

If OpenCode returns an error (for example, a missing API key), the step crashes, and that
counts as a failed try. After 3 tries, the engine asks you.

What the agent may do is set in `opencode/opencode.json`: it may **read and edit files**.
It may **not** run shell commands, use the web, leave its folder, or ask questions
(a question would make it wait forever). The model is set in the same file.

### Step 4: `write_contract` (model)

- **Does:** gives the agent the profile from step 2 and asks it to write `contract.yml`:
  ```yaml
  table: customers
  source: raw.customers
  description: One row per customer.
  primary_key: customer_id
  columns:
    - name: customer_id
      type: integer          # text, integer, bigint, numeric, boolean, date or timestamp
      nullable: false
      description: Unique id of the customer.
  ```
  If you sent comments, the task also has all your comments and the current contract.
- **Checks:**
  - the file is there, and it is valid YAML
  - the table has a description (the info card needs it later)
  - the table name is right, and the columns are **exactly** the CSV columns
  - every type is a known type, every `nullable` is true or false
  - the primary key is one of the columns
  - **the contract fits the real data** in `raw.<table>`. The check asks Postgres:
    can every value be cast to its type (`pg_input_is_valid(value, 'integer')`)?
    Does a `nullable: false` column have no empty values? Is the primary key unique?

### Step 5: `approve_contract` (human)

- **Does:** nothing. The run waits for you (see 4.3 B).
- **Checks:** you do: Approve, or send a comment for a new version.

### Step 6: `generate_code` (model)

The folder `output/<table>/` becomes a small **dbt project**.

- **Does:**
  1. Plain code writes the files that are always the same: `dbt_project.yml`,
     `profiles.yml` (how to connect to Postgres; the tables go to schema `silver`), and
     `models/sources.yml` (says that `raw.<table>` is a source).
  2. The agent writes the files that need thinking:
     - `models/<table>.sql`: selects from `raw.<table>` and casts each column to its type
     - `models/schema.yml`: column descriptions, and dbt tests: `unique` + `not_null` on
       the primary key, `not_null` on every `nullable: false` column
- **Checks:**
  - both files are there
  - every contract column is in the SQL
  - `schema.yml` has the tests `unique` and `not_null` on the primary key
  - **`dbt parse` passes.** dbt reads the whole project. If something is wrong
    (bad YAML, a wrong `ref`, bad Jinja), it fails, and the check shows dbt's error.

`dbt parse` only reads the code. It does not build the table. Step 7 does that.

### Step 7: `run_pipeline`

- **Does:** runs `dbt build` in `output/<table>/`. dbt makes the table `silver.<table>` from
  `raw.<table>` (with the casts from the agent's SQL), then runs the tests from `schema.yml`.
  The step reads `target/run_results.json` (dbt writes it) to get the status of every model and test.
- **Checks:**
  - dbt finished with no error, and every model and test is `success` or `pass`
  - **the real table is right.** We do not only trust dbt. The check asks Postgres:
    does `silver.<table>` have as many rows as `raw.<table>`? Does every column have the type
    from the contract (from `information_schema.columns`)?

If a test fails (for example, the primary key is not unique), the step fails 3 times and asks you.
Fix the data and press **Retry**.

### Step 8: `harvest_metadata`

- **Does:** reads the contract. Writes `info_card.yml` to `output/<table>/`: a YAML
  file with the table's description, intent, source, layer, freshness, primary key,
  entity mapping, and every column with its type and entity attribute.
- **Checks:** the file is there, is valid YAML, has the required fields
  (table, description, source, layer, primary_key, columns), and has the
  right number of columns.

This step uses no AI model. It is a phase 5 step, but it runs before `publish`,
so the info card is in the commit too.

### Step 9: `publish`

The generated code goes to its own git repository, `generated-repo/`. This is a pretend
**pull request**: one branch per run, and nobody merges it for you.

- **Does:**
  1. The first time: `git init`, with one commit on `main` (a `.gitignore` for `target/` and `logs/`).
  2. Makes the branch `run-<id>-<table>` from `main` (for example `run-18-customers`).
  3. Copies `output/<table>/` to `generated-repo/<table>/` (without `target/` and `logs/`),
     and commits it.
  4. Goes back to `main`.
- **Checks:**
  - the branch is there and points at the new commit
  - the commit has `contract.yml`, `info_card.yml`, `models/<table>.sql` and `models/schema.yml`
  - the `contract.yml` **in the commit** is the one you approved

To see the result on your computer:

```bash
git -C generated-repo log --all --oneline --graph
git -C generated-repo show run-18-customers --stat
```

To "merge the PR" yourself: `git -C generated-repo merge run-18-customers`.
Then Airflow builds it (see 5b).


### Step 10: `build_knowledge`

- **Does:** creates or updates nodes and edges in **Neo4j** for this table:
  - Nodes: the entity, the raw table, the silver table, each column, and the layer.
  - Edges: `IN_LAYER`, `HAS_COLUMN`, `MAPS_TO` (column → entity),
    `DERIVES_FROM` (silver → raw).
  Uses `MERGE` (find it, or create it) and `SET` (write the newest values), so running the
  same table twice is safe. Columns that are not in the table anymore are deleted.
- **Checks:** reads the graph back from Neo4j and compares it with the info card: the table is
  there with its edges, and the columns and types are exactly right. The message shows how many
  nodes and edges are **new** (0 is fine on a second run).

You can see the graph at http://localhost:7474 (the Neo4j browser). Try the query:
`MATCH (n) RETURN n` to see all nodes and edges.


### Step 11: `build_vectors`

- **Does:** embeds the info card into **Qdrant**. One vector point for the table
  and one per column. The text that is embedded is a plain-English description
  of what the table or column is. The embedding model is `all-MiniLM-L6-v2`
  (384 dimensions), running locally on CPU via `fastembed` (no API key needed).
  First it deletes the table's old points, so search never shows old columns or copies.
- **Checks:** at least one point was upserted. Reports the count.

You can see the vectors at http://localhost:6333/dashboard. The collection is
`data_catalog`. Each point has a payload with the table name, column name,
type, description, and the original text that was embedded.

---

## 5b. Airflow: build the merged code every day

The engine makes the code once. **Airflow** runs it again and again, on a schedule.
It is a separate container (`airflow`), and it does not talk to the engine.

http://localhost:8080 shows the DAG `build_silver` (a DAG is Airflow's word for a workflow).
The code is in `airflow/dags/build_silver.py`. It has two tasks:

1. **`export_main`**: `git archive main` copies the files **as they are in `main`** into a fresh
   folder. So only code that you merged is built. A branch you did not merge is never used,
   and neither are the files in `output/`.
2. **`dbt_build`**: for every table folder, `dbt build` (build `silver.<table>`, run the tests).
   If one table fails, the others are still built, and the task fails at the end.
   If `main` has no tables yet, it says so and passes.

The flow from a new CSV file to a daily table:

```
engine run (steps 1-9) → branch run-<id>-<table> → you merge it into main → Airflow builds it daily
```

How to use it:

- A new DAG starts **paused**. Click the toggle next to `build_silver` to turn on the daily schedule.
- Press **Trigger** (▶) to run it now. Click a task, then **Logs**, to see dbt's output.
- From the terminal: `docker compose exec airflow airflow dags test build_silver`

How it is set up (simple, for learning):

- `airflow standalone`: all Airflow parts in one container. Airflow keeps its own state in a
  SQLite file (in the Docker volume `airflow-data`), not in our Postgres.
- No login page (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`). Fine on your own computer only.
- dbt is in its own Python virtual environment (`/home/airflow/dbt-venv`), so dbt's packages
  and Airflow's packages cannot clash. Same dbt versions as in the engine.

After a run, the folder looks like this:

```
output/customers/
  contract.yml        written by the agent (step 4), approved by you (step 5)
  info_card.yml       written by harvest_metadata (step 8): description, entity, columns
  dbt_project.yml     written by code
  profiles.yml        written by code
  models/
    sources.yml       written by code
    customers.sql     written by the agent (step 6)
    schema.yml        written by the agent (step 6)
  target/, logs/      written by dbt parse
```

### What gets saved

After a successful run, `artifacts` looks like this (shortened):

```json
{
  "pick_file":      { "file_path": "/landing/customers.csv", "exists": true, "size_bytes": 913 },
  "profile_source": { "table_name": "customers", "row_count": 15,
                      "columns": [{ "column_name": "customer_id", "type": "integer", ... }],
                      "bad_row_lines": [] },
  "load_raw":       { "raw_table": "raw.customers", "rows_loaded": 15 },
  "write_contract": { "contract_path": "/output/customers/contract.yml",
                      "contract_yaml": "table: customers\n...", "agent_reply": "..." },
  "approve_contract": { "approved": true, "comment": null },
  "generate_code":  { "folder": "/output/customers", "model_sql": "select ...",
                      "schema_yml": "version: 2\n...", "agent_reply": "..." },
  "run_pipeline":   { "silver_table": "silver.customers", "exit_code": 0,
                      "nodes": [{ "name": "model.customers.customers", "status": "success" }, ...],
                      "log_tail": "..." },
  "publish":        { "repo": "/repo", "branch": "run-18-customers", "commit": "c72588b7...",
                      "files": ["customers/contract.yml", ...] },
  "harvest_metadata": { "card_path": "/output/customers/info_card.yml",
                        "card_yaml": "table: customers\n...", "table": "customers" },
  "build_knowledge":  { "table": "customers", "nodes_created": 12, "edges_created": 18 },
  "build_vectors":    { "table": "customers", "points_upserted": 8 }
}
```

A step reads what it needs from earlier steps here. For example, `load_raw` takes the
column names from `artifacts["profile_source"]`.

---

## 6. The sample files

In `landing/`:

| File                  | What happens                                                      |
|-----------------------|-------------------------------------------------------------------|
| `customers.csv`       | Good file. 15 rows. Loads into `raw.customers`.                   |
| `orders.csv`          | Good file. 20 rows. Loads into `raw.orders`.                      |
| `broken_products.csv` | Broken on purpose: line 4 has too few values, line 6 too many.    |
|                       | `profile_source` fails 3 times, then the engine asks you.         |

To try the human part: run `broken_products.csv`, wait for the question, fix lines 4
and 6 in the file, press **Retry**. The run then finishes.

You can add your own CSV files to `landing/`. Reload the web page to see them.

---

## 5c. The Context API: the single door (phase 5)

http://localhost:9000/docs

After a run, the knowledge graph (Neo4j) and the vector index (Qdrant) know about
the table. The **Context API** lets a human or another AI agent ask questions.

It has four tools, available as REST endpoints and (later) as MCP tools:

| Tool | Endpoint | What it does |
|------|----------|-------------|
| `search_catalog` | `GET /api/search?q=...` | Vector search. "Where is vehicle repair cost?" Returns the most relevant tables and columns. |
| `get_lineage` | `GET /api/lineage/{table}` | Graph traversal. "Where does customers come from?" Follows DERIVES_FROM edges. |
| `ask_about_table` | `GET /api/table/{table}` | Full info: the table's properties, all its columns, entity mapping, lineage. |
| `run_skill` | `POST /api/skill/{name}` | Runs a skill from `skills/`. First skill: `gap_analysis`. |

**Gap analysis example:**
```bash
curl -X POST http://localhost:9000/api/skill/gap_analysis \
  -H "Content-Type: application/json" \
  -d '{"expected": ["customers", "orders", "vehicles"], "layer": "silver"}'
```
Returns: 2 of 3 found, 1 gap (vehicles).

**Semantic search example:**
```bash
curl "http://localhost:9000/api/search?q=customer+email+address"
```
Returns the most relevant columns, even if you didn't name the exact table.

The Context API is the same for humans and agents. An AI agent calls it via MCP
(Model Context Protocol), using the same tools. The agent is an MCP client;
the Context API is the MCP server.

---

## 7. The web page

http://localhost:5173

- **Left:** start a new run (pick a workflow and a file), and the list of all runs with
  their status.
- **Right:** the selected run:
  - the steps: `✓` finished, `▶` current, `·` not started, the number of failed tries,
    and `(model)` or `(human)` for steps that are not plain code
  - buttons: **Next step**, **Run to the end** (or **Retry** / **Cancel** when stuck)
  - at `approve_contract`: your earlier comments, the contract, a comment box with **Send**,
    and **Approve** / **Cancel run**. In History, a comment shows as `💬 comment`.
    **Run to the end** stops here and waits for you.
  - **Contract** and **Generated dbt code**, when they exist
  - **Click a finished step** (`▸ show result`) to see what it made, in a readable form:
    - `pick_file`: the file path and size
    - `profile_source`: a table of the columns (name, guessed type, empty values, example)
    - `load_raw`: the row count and the first 20 rows of the raw table
    - `write_contract`: the agent's reply and `contract.yml`
    - `approve_contract`: your comments, and if you approved
    - `generate_code`: the agent's reply and each file with its path
    - `run_pipeline`: every dbt model and test with its status, and the first 20 rows of the silver table
    - `publish`: the branch, the commit and its files
    Each panel also shows the step's **check** result (for example "dbt parse OK").
    A finished run opens the last step by itself (for `create_model`: `build_vectors`).
  - at `approve_contract`, you can also open the profile table, to compare the contract with the data
  - **History:** every try, with passed / failed / comment and the message
  - **Saved state:** the `artifacts` JSON, exactly as stored in the database (click to open)

---

## 8. The API

The web page uses these endpoints. You can try them all at http://localhost:8000/docs.

| Method | Path                        | What it does                                   |
|--------|-----------------------------|------------------------------------------------|
| GET    | `/api/files`                | CSV files in `landing/`                        |
| GET    | `/api/workflows`            | Workflows and their steps (`name`, `who`)      |
| GET    | `/api/runs`                 | All runs, newest first                         |
| POST   | `/api/runs`                 | Start a run: `{"workflow": ..., "file_name": ...}` |
| GET    | `/api/runs/{id}`            | One run + its history                          |
| POST   | `/api/runs/{id}/advance`    | Do one step try                                |
| POST   | `/api/runs/{id}/run`        | Keep going until done or a human is needed     |
| POST   | `/api/runs/{id}/answer`     | Human answer: `{"action": "retry" \| "cancel" \| "approve" \| "comment", "comment": "..."}` |
| GET    | `/api/runs/{id}/preview?layer=raw` | First 20 rows of the raw table (`layer=silver`: the silver table) |

---

## 9. The code: where to look

```
engine/app/
  workflows.py   which steps, in which order (read this first)
  steps.py       each step's run() and check(); dbt and git are called from here
  engine.py      advance(): read → run → check → write; the 3-try limit; human answers
  state.py       load and save one row of engine.runs; the history log
  db.py          database connection; creates the tables on start
  main.py        the HTTP API (thin: it only calls engine.py and state.py)
  opencode.py    give one task to the OpenCode server and wait for it
  knowledge.py   write nodes and edges to Neo4j (phase 5)
  vectors.py     embed info cards and store them in Qdrant (phase 5)

opencode/
  Dockerfile     the OpenCode server image (version pinned)
  opencode.json  the model, the API key (from .env) and what the agent may do

context-api/app/
  main.py        the Context API server (FastAPI + will add MCP)
  tools.py       the four tools: search, lineage, table info, run_skill

skills/
  gap_analysis.md   the first skill: compare expected vs. actual tables
  entities.yml      business entities for entity mapping

web/src/
  App.jsx        the whole web page
  api.js         small functions that call the engine API
```

---

## 10. How to change things

### Add a new step

1. In `steps.py`, write two functions:
   ```python
   def my_step(state) -> dict:
       # do the work; read earlier results from state.artifacts["<step name>"]
       return {"something": 123}          # must be JSON-friendly

   def check_my_step(result, state) -> CheckResult:
       if result["something"] > 0:
           return CheckResult(True, "Looks good")
       return CheckResult(False, "Something is zero")
   ```
2. In `workflows.py`, add it to the list where it should run:
   ```python
   Step("my_step", run=my_step, check=check_my_step),
   ```

The engine needs no change. The web page shows the new step by itself.

### Add a new workflow

Add a new key to `WORKFLOWS` in `workflows.py` with its own list of steps.
It appears in the web page's workflow list. Ideas for later:
`update_model`, `incremental_load` (only new rows), `full_reload` (rebuild everything).

### Change the number of tries

Each `Step` has `max_attempts=3`. Change it per step, for example
`Step("x", run=..., check=..., max_attempts=5)`.

### Add a human step

```python
Step("approve_x", who="human", question="Is X good?", back_to="make_x"),
```

`back_to` is the step the run goes back to when the human sends a comment. That step can read
all comments from `state.artifacts["approve_x"]["comments"]` (a list, oldest first).

### Change the model or the agent's permissions

Edit `opencode/opencode.json` (for example `"model": "anthropic/claude-opus-5-5"`),
then restart OpenCode: `docker compose restart opencode`.

Code changes in `engine/app/` and `web/src/` reload by themselves. No restart is needed.

---

## 11. Useful commands

```bash
docker compose up -d --build     # start (or rebuild after changing requirements/package.json)
docker compose down              # stop
docker compose down -v           # stop AND delete both databases (start clean)
docker compose logs -f engine    # see the engine's logs
docker compose logs -f opencode  # see the agent's logs

# open a SQL shell in the engine's memory
docker compose exec engine-db psql -U engine -d engine
#   SELECT id, file_name, step_index, attempts, status FROM engine.runs;

# open a SQL shell in the warehouse (the data)
docker compose exec warehouse psql -U engine -d warehouse
#   SELECT * FROM raw.customers;
#   SELECT * FROM silver.customers;

# the separate git repo with the generated code
git -C generated-repo log --all --oneline --graph
git -C generated-repo merge run-18-customers     # "merge the PR": Airflow builds it from now on

# run the Airflow DAG now, in the terminal
docker compose exec airflow airflow dags test build_silver
docker compose logs -f airflow

# --- Phase 5: knowledge platform ---

# see the Neo4j knowledge graph in your browser
# http://localhost:7474   then run:  MATCH (n) RETURN n

# see the Qdrant vector index dashboard
# http://localhost:6333/dashboard

# search the data catalog (semantic search)
curl "http://localhost:9000/api/search?q=customer+email"

# ask about a table (full info + lineage)
curl "http://localhost:9000/api/table/customers"

# run gap analysis
curl -X POST http://localhost:9000/api/skill/gap_analysis \
  -H "Content-Type: application/json" \
  -d '{"expected": ["customers", "orders", "vehicles"], "layer": "silver"}'
```

---

## 12. What comes next

- **Phase 5 (in progress):** Data Knowledge Context Platform. Metadata harvester, knowledge
  graph (Neo4j), vector index (Qdrant), Context API (MCP server), skills library.
  See `docs/PLAN.md` for the full plan.
- **Phase 4 (optional):** Snowflake as a second target, more workflows (`update_model`,
  `incremental_load`, `full_reload`).
- **Later, maybe:** column renames in the contract; one output folder per run;
  rules in the contract; gold and diamond medallion layers. See `docs/PLAN.md`.

---

## 13. Words used here

- **Landing zone:** the folder where new files arrive (`landing/`).
- **Run:** one workflow working on one file.
- **Workflow:** an ordered list of steps.
- **Step:** one small job with a `run` and a `check`.
- **Check (validator):** code that says if a step's result is good.
- **State:** where a run is right now. Stored in `engine.runs`.
- **Artifacts:** the saved results of finished steps.
- **Raw layer:** data exactly as it came, all text.
- **Silver layer:** cleaned, typed data (built by dbt in step 7).
- **Generated repo:** the separate git repository with the generated code (`generated-repo/`).
- **Airflow:** a tool that runs jobs on a schedule. A job is a **DAG**: tasks in a fixed order.
- **Contract:** a YAML file that says what the table should look like: columns, types,
  primary key, which columns may be empty.
- **OpenCode:** an open-source AI coding agent. It reads and writes files, and uses Claude.
- **dbt:** a tool that turns SQL `select` files into tables, and tests them.
- **Human step:** a step that a person does (Approve, or a comment for a new version). It has no code to run.
- **Info card:** a YAML file per table with its description, intent, source, layer, entity mapping, and columns.
- **Knowledge graph:** a graph of nodes (entities, tables, columns, layers) and edges (derives_from, has_column, maps_to). Stored in Neo4j.
- **Neo4j:** a graph database. Nodes and edges, queried with Cypher.
- **Qdrant:** a vector database. Stores embeddings (numbers that capture meaning) for semantic search.
- **Embedding:** a list of numbers that captures the meaning of a text. Similar texts have similar embeddings.
- **fastembed:** a lightweight Python library that turns text into embeddings on CPU, no GPU needed.
- **Context API:** an MCP server that answers questions about the data catalog. The single door.
- **MCP (Model Context Protocol):** a standard way for an AI agent to call tools on a server. JSON-RPC over HTTP.
- **Skill:** a `.md` file in `skills/` that describes a reusable task (for example: gap analysis).
- **Entity:** a business concept (Customer, Vehicle, RepairOrder). Tables and columns map to entities.
- **Medallion:** the layer architecture: raw (as-is), silver (typed), gold (aggregated), diamond (curated).
