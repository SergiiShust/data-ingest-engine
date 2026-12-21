# Data Ingest Engine (PoC)

A small state machine in Python that takes a CSV file from a landing folder
and loads it into Postgres, one checked step at a time.

## Run it

    docker compose up --build

- Web UI: http://localhost:5173
- Engine API (try the endpoints): http://localhost:8000/docs
- Postgres: localhost:5433, user `engine`, password `engine`, database `warehouse`

## How it works

Full explanation: [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md)

Read the code in this order:

1. `engine/app/workflows.py`: which steps a workflow has, in which order.
2. `engine/app/steps.py`: each step = a `run` function + a `check` function.
3. `engine/app/engine.py`: `advance()` = read state, run step, check, save state.
4. `engine/app/state.py`: the state is one row in `engine.runs`.

Rules:
- A step that fails its check is tried again, at most 3 times.
- After 3 failures the run stops with status `waiting_for_human`.
  You fix the problem and press Retry in the UI.
- The check looks at the result, not at how it was made.

## Try it

- `customers.csv`, `orders.csv`: good files, they load into `raw.customers` and `raw.orders`.
- `broken_products.csv`: has bad lines on purpose. Watch it fail 3 times and ask you a question.
  Fix the file in `landing/`, then press Retry.

## Phases

- Phase 1 (now): pick_file, profile_source, load_raw. No model.
- Phase 2: OpenCode writes the data model and code; human approve step.
- Phase 3: dbt builds silver, Airflow triggers it, output goes to a local git repo.
