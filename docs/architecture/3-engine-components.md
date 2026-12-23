# 3. Engine components: a thin API, a small state machine, and steps that do the work

- **Diagram type:** C4 level 3, component diagram.
- **Scope:** the Engine API container. Components are the Python modules in `engine/app/`,
  plus the dbt Core and git commands. Boxes outside the dashed line are other containers, shown for context.
- **Level above:** [2-containers.md](2-containers.md). Back to the [index](README.md).

```mermaid
---
title: "Components: Engine API container (C4 level 3)"
---
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart TB
  VITE("<b>Web server</b><br/><i>[Container: Node 22, Vite 5]</i><br/>Forwards /api/* calls<br/>from the web UI.")
  EDB[("<b>Engine database</b><br/><i>[Container: database, PostgreSQL 16]</i><br/>Schema engine: run state, history.")]
  PG[("<b>Warehouse</b><br/><i>[Container: database, PostgreSQL 16]</i><br/>Schemas raw, silver.")]

  subgraph ENGAPI["Engine API [Container: Python 3.12, FastAPI]"]
    direction TB
    MAIN("<b>main.py</b><br/><i>[Component: FastAPI routes]</i><br/>Thin HTTP API: files, workflows,<br/>runs, advance, answer, preview.")
    WF("<b>workflows.py</b><br/><i>[Component: Python module]</i><br/>The router: each workflow is<br/>an ordered list of Steps.")
    DB("<b>db.py</b><br/><i>[Component: Python, psycopg 3]</i><br/>Opens connections to the two<br/>databases; creates schemas<br/>and tables on start.")
    ENG("<b>engine.py</b><br/><i>[Component: state machine]</i><br/>advance(): read, run, check,<br/>write. 3-try limit. answer().")
    ST("<b>state.py</b><br/><i>[Component: Python module]</i><br/>Loads and saves one engine.runs<br/>row; writes the history log.")
    STEPS("<b>steps.py</b><br/><i>[Component: Python module]</i><br/>run() and check() of each step:<br/>pick, profile, load, contract,<br/>code, pipeline, publish.")
    DBT("<b>dbt Core</b><br/><i>[Component: CLI 1.12, dbt-postgres]</i><br/>dbt parse checks the project;<br/>dbt build makes the table + tests.")
    GIT("<b>git</b><br/><i>[Component: CLI 2.47]</i><br/>Commits the code on<br/>a branch per run.")
    OCP("<b>opencode.py</b><br/><i>[Component: Python, httpx]</i><br/>ask_agent(): new session, send<br/>the task, wait (max 10 min).")
  end

  OUT[["<b>Output folder</b><br/><i>[Container: file store]</i><br/>output/#lt;table#gt;/ dbt project"]]
  OC("<b>OpenCode server</b><br/><i>[Container: Node 22, opencode]</i><br/>Runs the agent with Claude.")
  REPO[["<b>Generated repo</b><br/><i>[Container: git repository]</i><br/>generated-repo/, one branch per run"]]
  LND[["<b>Landing folder</b><br/><i>[Container: file store]</i><br/>landing/*.csv, read-only"]]

  VITE -- "Forwards /api/* to<br/><i>[HTTP JSON :8000]</i>" --> MAIN
  MAIN -- "Lists workflows<br/><i>[Python call]</i>" --> WF
  MAIN -- "Creates tables; reads preview<br/><i>[Python call]</i>" --> DB
  MAIN -- "advance(), run, answer()<br/><i>[Python call]</i>" --> ENG
  MAIN -- "Creates, loads runs<br/><i>[Python call]</i>" --> ST
  ENG -- "Gets the steps<br/><i>[Python call]</i>" --> WF
  ENG -- "Loads, saves state; logs tries<br/><i>[Python call]</i>" --> ST
  ENG -- "Calls run(), then check()<br/><i>[via Step objects]</i>" --> STEPS
  ST -- "Uses a connection<br/><i>[Python call]</i>" --> DB
  STEPS -- "Loads raw rows (COPY);<br/>checks contract vs data<br/><i>[Python call]</i>" --> DB
  STEPS -- "Runs dbt parse, dbt build<br/><i>[subprocess]</i>" --> DBT
  STEPS -- "Runs git commands<br/><i>[subprocess]</i>" --> GIT
  STEPS -- "Asks the agent<br/><i>[Python call]</i>" --> OCP
  DB -- "Run state<br/><i>[SQL, TCP :5432]</i>" --> EDB
  DB -- "Raw and silver data<br/><i>[SQL, TCP :5432]</i>" --> PG
  STEPS -- "Writes dbt project files;<br/>reads agent files<br/><i>[file I/O]</i>" --> OUT
  DBT -- "Reads the project<br/><i>[file read]</i>" --> OUT
  DBT -- "Builds silver.#lt;table#gt;, runs tests<br/><i>[SQL, dbt-postgres, TCP :5432]</i>" --> PG
  GIT -- "Branch, commit<br/><i>[file I/O]</i>" --> REPO
  STEPS -- "Copies the table's folder in<br/><i>[file I/O]</i>" --> REPO
  STEPS -- "Reads the CSV file<br/><i>[file read]</i>" --> LND
  OCP -- "Creates a session, sends the task<br/><i>[HTTP JSON :4096]</i>" --> OC

  classDef comp fill:#ffffff,stroke:#8fb2d6,stroke-width:2px,color:#10131a
  classDef cont fill:#ffffff,stroke:#2e6db0,stroke-width:2px,color:#10131a
  class MAIN,WF,DB,ENG,ST,STEPS,DBT,GIT,OCP comp
  class VITE,EDB,PG,OUT,OC,LND,REPO cont
  style ENGAPI fill:#ffffff,stroke:#2e6db0,stroke-width:2px,stroke-dasharray:8 5,color:#2e6db0
```

`main.py` only turns HTTP calls into Python calls. `engine.py` does one step try per call
(read state, run, check, write state) and keeps nothing in memory. `steps.py` holds each step's
`run()` and `check()`. It is the only module that reaches the files, the agent, dbt and git.

## Key

| What you see | Meaning |
|--------------|---------|
| Rounded box, light blue outline | Component: a module inside the Engine API |
| Rounded box, blue outline | Another container, shown for context |
| Cylinder | Database |
| Box with double lines on the sides | Folder on disk (file store) |
| Dashed border | Boundary of the Engine API container |
| Solid line, one arrowhead | Call or dependency, from the element that starts it to the element it uses |
| *[brackets]* | Technology, protocol or port |

No arrow here leaves your machine, so there is no red line. Full notation and acronyms:
[README.md](README.md#notation-the-same-in-all-diagrams).

## Elements

| Name | Type | Technology | Description | Reference |
|------|------|------------|-------------|-----------|
| main.py | Component | FastAPI routes | Thin HTTP API: files, workflows, runs, advance, answer, preview | [main.py](../../engine/app/main.py), [HOW-IT-WORKS.md §8](../HOW-IT-WORKS.md#8-the-api) |
| workflows.py | Component | Python module | The router: each workflow is an ordered list of `Step`s | [workflows.py](../../engine/app/workflows.py) |
| engine.py | Component | Python, state machine | `advance()`: read, run, check, write. 3-try limit. `answer()` for human answers | [engine.py](../../engine/app/engine.py), [HOW-IT-WORKS.md §4](../HOW-IT-WORKS.md#4-a-run-from-start-to-end) |
| state.py | Component | Python module | Loads and saves one `engine.runs` row; writes `engine.run_events` | [state.py](../../engine/app/state.py) |
| db.py | Component | Python, psycopg 3 | Opens connections: `connect_engine_db()` (run state) and `connect_warehouse()` (data); creates the schemas and tables on start | [db.py](../../engine/app/db.py) |
| steps.py | Component | Python module | `run()` and `check()` of each step: pick, profile, load, contract, code, pipeline, publish | [steps.py](../../engine/app/steps.py), [HOW-IT-WORKS.md §5](../HOW-IT-WORKS.md#5-the-steps-of-create_model) |
| opencode.py | Component | Python, httpx | `ask_agent()`: new session, send the task, wait (max 10 min) | [opencode.py](../../engine/app/opencode.py) |
| dbt Core | Component | CLI 1.12, dbt-postgres | `dbt parse` checks the generated project; `dbt build` makes `silver.<table>` and runs the tests | [requirements.txt](../../engine/requirements.txt), [dbt parse](https://docs.getdbt.com/reference/commands/parse), [dbt build](https://docs.getdbt.com/reference/commands/build) |
| git | Component | CLI 2.47 (Debian package) | Makes the generated repo; commits each run on its own branch | [Dockerfile](../../engine/Dockerfile), `git()` in [steps.py](../../engine/app/steps.py) |
| Web server | Container | Node 22, Vite 5 | Forwards `/api/*` calls from the web UI | [vite.config.js](../../web/vite.config.js) |
| Engine database | Container: database | PostgreSQL 16 (`engine-db`) | Schema `engine`: run state and history | [docker-compose.yml](../../docker-compose.yml) |
| Warehouse | Container: database | PostgreSQL 16 (`warehouse`) | Schemas `raw` and `silver` | [docker-compose.yml](../../docker-compose.yml) |
| Output folder | Container: file store | `output/` | `output/<table>/` dbt project | – |
| Generated repo | Container: git repository | `generated-repo/` | One branch per run with the table's code | – |
| OpenCode server | Container | Node 22, opencode 1.19.6 | Runs the agent with Claude | [opencode.json](../../opencode/opencode.json) |
| Landing folder | Container: file store | `landing/`, read-only | The CSV files | [landing/](../../landing/) |

## Arrows

| From | To | What it means | Technology / protocol |
|------|----|---------------|-----------------------|
| Web server | main.py | Forwards `/api/*` | HTTP JSON :8000 |
| main.py | workflows.py | Lists the workflows | Python call |
| main.py | db.py | Creates the tables on start; reads the raw-table preview | Python call |
| main.py | engine.py | `advance()`, run to the end, `answer()` | Python call |
| main.py | state.py | Creates and loads runs | Python call |
| engine.py | workflows.py | Gets the steps of the run's workflow | Python call |
| engine.py | state.py | Loads and saves state; logs each try | Python call |
| engine.py | steps.py | Calls the step's `run()`, then its `check()` | Through `Step` objects |
| state.py | db.py | Uses a connection | Python call |
| steps.py | db.py | Loads raw rows (`COPY`); checks the contract against the data | Python call |
| steps.py | dbt Core | Runs `dbt parse` and `dbt build` | Subprocess |
| steps.py | git | Runs git commands (`checkout`, `add`, `commit`, `show`) | Subprocess |
| steps.py | opencode.py | Asks the agent (model steps only) | Python call |
| db.py | Engine database | Reads and writes run state (for state.py) | SQL, TCP :5432 |
| db.py | Warehouse | Reads and writes raw and silver data (for steps.py and the preview) | SQL, TCP :5432 |
| steps.py | Output folder | Writes the fixed dbt files; reads the agent's files | File I/O |
| dbt Core | Output folder | Reads the dbt project | File read |
| dbt Core | Warehouse | Builds `silver.<table>` and runs the tests | SQL, dbt-postgres, TCP :5432 |
| git | Generated repo | Makes a branch and a commit | File I/O |
| steps.py | Generated repo | Copies the table's folder in (without `target/` and `logs/`) | File I/O |
| steps.py | Landing folder | Reads the CSV file | File read |
| opencode.py | OpenCode server | Creates a session, sends the task | HTTP JSON :4096 |

## References

- C4 component diagram: <https://c4model.com/diagrams/component>
- How a step and its check work: [HOW-IT-WORKS.md §4 and §5](../HOW-IT-WORKS.md#4-a-run-from-start-to-end)
- Design rules (state in Postgres, one step try per call, 3 tries): [CLAUDE.md](../../CLAUDE.md)
- OpenCode server API: <https://opencode.ai/docs/server/>
- Postgres `pg_input_is_valid` (contract check): <https://www.postgresql.org/docs/16/functions-info.html>
- psycopg 3: <https://www.psycopg.org/psycopg3/docs/>, httpx: <https://www.python-httpx.org/>, FastAPI: <https://fastapi.tiangolo.com/>
