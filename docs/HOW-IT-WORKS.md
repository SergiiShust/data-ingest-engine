# How the Data Ingest Engine works

This document explains what the app does, step by step, in simple words.
It describes **phase 1**: a CSV file goes into Postgres. No AI model is used yet.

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

Everything runs in Docker. `docker-compose.yml` starts 3 services:

| Service    | What it is                     | Address                        |
|------------|--------------------------------|--------------------------------|
| `postgres` | The database                   | `localhost:5433`               |
| `engine`   | Python state machine + API     | http://localhost:8000/docs     |
| `web`      | React web page                 | http://localhost:5173          |

And one folder:

- `landing/`: the **landing zone**. Put CSV files here. The engine can read them,
  but it cannot change them (the folder is mounted read-only).

How they talk to each other:

```
Browser  ──>  web (React)  ──/api/...──>  engine (Python)  ──>  postgres
                                              │
                                              └── reads CSV files from landing/
```

The web page never talks to the database. It only calls the engine API.

---

## 3. The database

One Postgres database called `warehouse`, with two schemas:

### Schema `engine`: the engine's memory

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

### Schema `raw`: the loaded data

One table per CSV file, for example `raw.customers`.

- Every column is `TEXT`. In the raw layer we keep values **exactly** as they came.
- Empty values become `NULL`.
- Two extra columns: `_source_file` (which file the row came from) and
  `_loaded_at` (when it was loaded).

Typed, clean tables (numbers as numbers, dates as dates) come later in a `silver` schema.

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

The web page shows the question and two buttons:

- **Retry**: you fixed the problem (for example, you fixed the CSV file).
  The status goes back to `running`, and the step gets 3 new tries.
- **Cancel**: the status becomes `cancelled`. The run is finished.

---

## 5. The steps of `create_model` (phase 1)

All steps are in `engine/app/steps.py`. The order is in `engine/app/workflows.py`.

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

### What gets saved

After a successful run, `artifacts` looks like this (shortened):

```json
{
  "pick_file":      { "file_path": "/landing/customers.csv", "exists": true, "size_bytes": 913 },
  "profile_source": { "table_name": "customers", "row_count": 15,
                      "columns": [{ "column_name": "customer_id", "type": "integer", ... }],
                      "bad_row_lines": [] },
  "load_raw":       { "raw_table": "raw.customers", "rows_loaded": 15 }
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

## 7. The web page

http://localhost:5173

- **Left:** start a new run (pick a workflow and a file), and the list of all runs with
  their status.
- **Right:** the selected run:
  - the steps: `✓` finished, `▶` current, `·` not started, and the number of failed tries
  - buttons: **Next step**, **Run to the end** (or **Retry** / **Cancel** when stuck)
  - **History:** every try, with passed / failed and the message
  - **Data:** the first 20 rows of the loaded raw table
  - **Saved state:** the `artifacts` JSON, exactly as stored in the database

---

## 8. The API

The web page uses these endpoints. You can try them all at http://localhost:8000/docs.

| Method | Path                        | What it does                                   |
|--------|-----------------------------|------------------------------------------------|
| GET    | `/api/files`                | CSV files in `landing/`                        |
| GET    | `/api/workflows`            | Workflows and their step names                 |
| GET    | `/api/runs`                 | All runs, newest first                         |
| POST   | `/api/runs`                 | Start a run: `{"workflow": ..., "file_name": ...}` |
| GET    | `/api/runs/{id}`            | One run + its history                          |
| POST   | `/api/runs/{id}/advance`    | Do one step try                                |
| POST   | `/api/runs/{id}/run`        | Keep going until done or a human is needed     |
| POST   | `/api/runs/{id}/answer`     | Human answer: `{"action": "retry"}` or `"cancel"` |
| GET    | `/api/runs/{id}/preview`    | First 20 rows of the raw table                 |

---

## 9. The code: where to look

```
engine/app/
  workflows.py   which steps, in which order (read this first)
  steps.py       each step's run() and check()
  engine.py      advance(): read → run → check → write; the 3-try limit; human answers
  state.py       load and save one row of engine.runs; the history log
  db.py          database connection; creates the tables on start
  main.py        the HTTP API (thin: it only calls engine.py and state.py)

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

Code changes in `engine/app/` and `web/src/` reload by themselves. No restart is needed.

---

## 11. Useful commands

```bash
docker compose up -d --build     # start (or rebuild after changing requirements/package.json)
docker compose down              # stop
docker compose down -v           # stop AND delete the database (start clean)
docker compose logs -f engine    # see the engine's logs

# open a SQL shell in the database
docker compose exec postgres psql -U engine -d warehouse
#   SELECT id, file_name, step_index, attempts, status FROM engine.runs;
#   SELECT * FROM raw.customers;
```

---

## 12. What comes next

- **Phase 2:** OpenCode (an AI coding agent) writes the data model (a "contract":
  tables, columns, types, keys) and the SQL/dbt code. A new **human approve** step:
  you approve the contract in the web page before code is written.
  The model only works **inside** a step, and its result still goes through a check.
- **Phase 3:** dbt builds typed `silver` tables from `raw`. Airflow runs dbt.
  The generated code is saved to a local git repository.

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
- **Silver layer:** cleaned, typed data (later).
