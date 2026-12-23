# 2. Containers: the engine is the hub; only OpenCode talks to Claude

- **Diagram type:** C4 level 2, container diagram.
- **Scope:** inside the Data Ingest Engine. Containers are things that run or hold data:
  six Docker Compose services, the web UI in your browser, and three folders shared with Docker.
- **Level above:** [1-system-context.md](1-system-context.md). **Next level:** [3-engine-components.md](3-engine-components.md).
  Back to the [index](README.md).

```mermaid
---
title: "Containers: Data Ingest Engine (C4 level 2)"
---
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart TB
  P(["<b>Data engineer</b><br/><i>[Person]</i><br/>Runs workflows;<br/>approves or comments."])
  AN("<b>Anthropic API</b><br/><i>[Software system, external]</i><br/>Claude model<br/>claude-sonnet-5-5.")

  subgraph SYS["Data Ingest Engine [Software system]"]
    direction TB
    SPA["<b>Web UI</b><br/><i>[Container: SPA, React 18]</i><br/>Runs in your browser. Lists runs,<br/>shows each step's result,<br/>sends Approve or a comment."]
    LND[["<b>Landing folder</b><br/><i>[Container: file store, landing/]</i><br/>CSV files to ingest.<br/>Mounted read-only into the engine."]]
    VITE("<b>Web server</b><br/><i>[Container: Node 22, Vite 5]</i><br/>Dev server. Serves the web UI<br/>and forwards /api/* calls<br/>to the engine.")
    ENG("<b>Engine API</b><br/><i>[Container: Python 3.12, FastAPI]</i><br/>State machine: advance() does<br/>one step try. Runs code checks,<br/>dbt Core 1.12 and git.")
    OC("<b>OpenCode server</b><br/><i>[Container: Node 22, opencode 1.19.6]</i><br/>AI coding agent. May read and<br/>edit files only. Model and rights<br/>are set in opencode.json.")
    EDB[("<b>Engine database</b><br/><i>[Container: database, PostgreSQL 16]</i><br/>The engine's memory:<br/>engine.runs: state of each run<br/>engine.run_events: history")]
    PG[("<b>Warehouse</b><br/><i>[Container: database, PostgreSQL 16]</i><br/>The data:<br/>raw.#lt;table#gt;: CSV rows as text<br/>silver.#lt;table#gt;: typed rows (dbt)")]
    OUT[["<b>Output folder</b><br/><i>[Container: file store, output/]</i><br/>One small dbt project per table:<br/>contract.yml, models/#lt;table#gt;.sql,<br/>schema.yml, sources.yml"]]
    AF("<b>Airflow</b><br/><i>[Container: Python 3.12, Airflow 3.4.1 standalone]</i><br/>DAG build_silver, daily: takes<br/>the code merged into main,<br/>runs dbt build per table.")
    REPO[["<b>Generated repo</b><br/><i>[Container: git repository, generated-repo/]</i><br/>A separate local git repo.<br/>One branch per run, with the<br/>table's contract and dbt code."]]
  end

  P -- "Starts runs, approves or comments<br/><i>[web browser, HTTP :5173]</i>" --> SPA
  P -- "Drops CSV files into<br/><i>[file copy]</i>" --> LND
  SPA -- "Loads the app; calls /api/* through<br/><i>[HTTP JSON :5173]</i>" --> VITE
  VITE -- "Forwards /api/* to<br/><i>[HTTP JSON :8000]</i>" --> ENG
  ENG -- "Reads CSV files<br/><i>[file read, read-only mount]</i>" --> LND
  ENG -- "Sends one task per model step; waits<br/><i>[HTTP JSON :4096]</i>" --> OC
  OC -- "Sends prompts, gets replies<br/><i>[HTTPS, API key]</i>" --> AN
  ENG -- "Loads raw; checks data;<br/>dbt builds silver tables<br/><i>[SQL, psycopg 3, COPY, TCP :5432]</i>" --> PG
  ENG -- "Writes dbt files, reads agent files,<br/>runs dbt parse and dbt build<br/><i>[file I/O, subprocess]</i>" --> OUT
  OC -- "Writes contract.yml and dbt model files<br/><i>[file I/O, shared mount]</i>" --> OUT
  ENG -- "Commits the code on a new branch<br/><i>[git CLI, subprocess]</i>" --> REPO
  P -- "Triggers and watches the DAG;<br/>merges a run's branch into main<br/><i>[web browser, HTTP :8080; git]</i>" --> AF
  AF -- "Reads main only<br/><i>[git archive, read-only mount]</i>" --> REPO
  AF -- "dbt builds silver tables<br/><i>[SQL, dbt-postgres, TCP :5432]</i>" --> PG
  ENG -- "Reads and writes run state<br/><i>[SQL, psycopg 3, TCP :5432]</i>" --> EDB

  classDef person fill:#ffffff,stroke:#0b4f8a,stroke-width:3px,color:#10131a
  classDef cont fill:#ffffff,stroke:#2e6db0,stroke-width:2px,color:#10131a
  classDef ext fill:#eceef0,stroke:#6b7078,stroke-width:2px,color:#10131a
  class P person
  class SPA,LND,VITE,ENG,OC,EDB,PG,OUT,REPO,AF cont
  class AN ext
  style SYS fill:#ffffff,stroke:#0b4f8a,stroke-width:2px,stroke-dasharray:8 5,color:#0b4f8a
  linkStyle 6 stroke:#c0392b,stroke-width:2.5px
```

The engine is the only container that reads the landing folder, uses the engine database and calls OpenCode.
There are two databases on purpose: the engine database holds the engine's memory (run state), the warehouse holds the data.
Airflow and dbt only need the warehouse.
OpenCode is the only container with the Anthropic credential, and the only one that reaches the internet.
The engine and OpenCode share the output folder: the agent writes files there, and the engine's code checks read them.
Only the engine writes to the generated repo. OpenCode cannot see it.
Airflow reads the generated repo read-only, and only what is merged into `main`.

## Key

| What you see | Meaning |
|--------------|---------|
| Stadium shape, thick dark blue outline | Person |
| Rounded box, blue outline | Container that runs code (a Docker service) |
| Box with square corners | Container that runs in your web browser |
| Cylinder | Database |
| Box with double lines on the sides | Folder on disk (file store), mounted into Docker |
| Rounded box, grey fill | External system (not ours) |
| Dashed border | Boundary of the Data Ingest Engine system |
| Solid line, one arrowhead | Call or dependency, from the element that starts it to the element it uses |
| Red line | Data leaves your machine over the internet |
| *[brackets]* | Technology, protocol or port |

Full notation and acronyms: [README.md](README.md#notation-the-same-in-all-diagrams).

## Elements

| Name | Type | Technology | Description | Reference |
|------|------|------------|-------------|-----------|
| Data engineer | Person | – | Runs workflows; approves or comments | – |
| Web UI | Container: SPA | React 18, in the browser | Lists runs, shows each step's result, sends Approve or a comment | [web/src/App.jsx](../../web/src/App.jsx), [web/src/api.js](../../web/src/api.js) |
| Web server | Container | Node 22, Vite 5 dev server, port 5173 | Serves the web UI and forwards `/api/*` to the engine | [web/vite.config.js](../../web/vite.config.js) |
| Engine API | Container | Python 3.12, FastAPI, uvicorn, dbt Core 1.12, git, port 8000 | State machine: `advance()` does one step try; runs the code checks, `dbt parse`, `dbt build` and git | [engine/app/](../../engine/app/), [engine/Dockerfile](../../engine/Dockerfile) |
| OpenCode server | Container | Node 22, `opencode serve` 1.19.6, port 4096 (Docker only) | AI coding agent. May read and edit files only. Holds the only Anthropic credential | [opencode/opencode.json](../../opencode/opencode.json), [opencode/Dockerfile](../../opencode/Dockerfile) |
| Engine database | Container: database | PostgreSQL 16 (service `engine-db`), port 5434 from your Mac | The engine's memory: `engine.runs` (state), `engine.run_events` (history) | [engine/app/db.py](../../engine/app/db.py), [HOW-IT-WORKS.md §3](../HOW-IT-WORKS.md#3-the-databases) |
| Warehouse | Container: database | PostgreSQL 16 (service `warehouse`), port 5433 from your Mac | The data: `raw.<table>` (CSV rows as text), `silver.<table>` (typed rows, built by dbt) | [engine/app/db.py](../../engine/app/db.py), [HOW-IT-WORKS.md §3](../HOW-IT-WORKS.md#3-the-databases) |
| Landing folder | Container: file store | `landing/`, mounted read-only | CSV files to ingest | [landing/](../../landing/) |
| Output folder | Container: file store | `output/`, mounted in engine and OpenCode | One small dbt project per table | [HOW-IT-WORKS.md §5, step 6](../HOW-IT-WORKS.md#step-6-generate_code-model) |
| Airflow | Container | Python 3.12, Airflow 3.4.1 (`airflow standalone`, SQLite, LocalExecutor), dbt in its own venv, port 8080 | DAG `build_silver`: daily, `git archive main`, then `dbt build` per table | [airflow/dags/build_silver.py](../../airflow/dags/build_silver.py), [airflow/Dockerfile](../../airflow/Dockerfile) |
| Generated repo | Container: git repository | `generated-repo/`, mounted in the engine (read-write) and Airflow (read-only) | A separate local git repo: one branch per run with the table's code | [HOW-IT-WORKS.md §5, step 8](../HOW-IT-WORKS.md#step-8-publish) |
| Anthropic API | Software system, external | HTTPS | Claude model `claude-sonnet-5-5` | [Claude API](https://platform.claude.com/docs/en/api/overview) |

## Arrows

| From | To | What it means | Technology / protocol |
|------|----|---------------|-----------------------|
| Data engineer | Web UI | Starts runs, approves or comments | Web browser, HTTP :5173 |
| Data engineer | Landing folder | Drops CSV files into it | File copy |
| Web UI | Web server | Loads the app; calls `/api/*` through it | HTTP JSON :5173 |
| Web server | Engine API | Forwards `/api/*` | HTTP JSON :8000 |
| Engine API | Landing folder | Reads CSV files | File read, read-only mount |
| Engine API | OpenCode server | Sends one task per model step and waits: `POST /session`, then `POST /session/{id}/message` | HTTP JSON :4096 |
| OpenCode server | Anthropic API | Sends prompts, gets replies | HTTPS, API key or auth token |
| Engine API | Engine database | Reads and writes run state and the history log | SQL, psycopg 3, TCP :5432 |
| Engine API | Warehouse | Loads raw tables; checks the contract and the silver table against the data; dbt builds silver tables | SQL, psycopg 3, `COPY`, dbt-postgres, TCP :5432 |
| Engine API | Output folder | Writes the fixed dbt files, reads the agent's files, runs `dbt parse` and `dbt build` | File I/O, subprocess |
| OpenCode server | Output folder | Writes `contract.yml` and the dbt model files | File I/O, shared mount |
| Engine API | Generated repo | Copies the table's folder in and commits it on branch `run-<id>-<table>` | git CLI, subprocess |
| Data engineer | Airflow | Triggers and watches the DAG; merges a run's branch into `main` (with git, on the computer) | Web browser, HTTP :8080; git |
| Airflow | Generated repo | Copies the code from `main` into a temp folder | `git archive`, read-only mount |
| Airflow | Warehouse | `dbt build` makes `silver.<table>` and runs the tests | SQL, dbt-postgres, TCP :5432 |

## References

- C4 container diagram: <https://c4model.com/diagrams/container>
- Services, ports and mounts: [docker-compose.yml](../../docker-compose.yml)
- OpenCode server API (the 2 endpoints we use): <https://opencode.ai/docs/server/>, and our client [engine/app/opencode.py](../../engine/app/opencode.py)
- Agent permissions: <https://opencode.ai/docs/permissions/>
- Vite proxy: <https://vite.dev/config/server-options>
- Postgres `COPY`: <https://www.postgresql.org/docs/16/sql-copy.html>
- dbt `parse`: <https://docs.getdbt.com/reference/commands/parse>
- dbt `build`: <https://docs.getdbt.com/reference/commands/build>
- Airflow standalone: <https://airflow.apache.org/docs/apache-airflow/stable/start.html>
