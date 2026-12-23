# Data Ingest Engine (PoC)

A small state machine in Python that takes a CSV file from a landing folder,
loads it into Postgres, and lets an AI coding agent (OpenCode + Claude) write
a data contract and dbt code for it, one checked step at a time.
Then dbt builds a typed table, the code is committed to a local git repo,
and Airflow rebuilds the table every day.

## Demo video

[docs/demo/demo.mp4](docs/demo/demo.mp4) (2 minutes, no sound): one run of `customers.csv` from start to end.
The 3 plain-code steps, the AI writes the contract and you approve it, the AI writes the dbt code,
`dbt build` makes the typed table, the code is committed to git, and Airflow builds it from `main`.

## Run it

You need Docker (Docker Desktop on a Mac). Get the code:

    git clone https://github.com/SergiiShust/data-ingest-engine.git
    cd data-ingest-engine

Create `.env` in this folder with your Anthropic API key (never commit it):

    ANTHROPIC_API_KEY=sk-ant-...

No key yet? Temporary way: sign in with the `ant` CLI (`ant auth login`), then run
`sh scripts/use-ant-token.sh`. It puts a short-lived token in `.env` as `ANTHROPIC_AUTH_TOKEN`.
When it expires, run the script again.

Then:

    docker compose up -d --build

- Web UI: http://localhost:5173
- Engine API (try the endpoints): http://localhost:8000/docs
- Airflow: http://localhost:8080 (no login, local only)
- Postgres warehouse (the data): localhost:5433, user `engine`, password `engine`, database `warehouse`
- Postgres engine-db (the engine's memory): localhost:5434, user `engine`, password `engine`, database `engine`

## How it works

Full explanation: [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md)

Read the code in this order:

1. `engine/app/workflows.py`: which steps a workflow has, in which order.
2. `engine/app/steps.py`: each step = a `run` function + a `check` function.
3. `engine/app/engine.py`: `advance()` = read state, run step, check, save state.
4. `engine/app/state.py`: the state is one row in `engine.runs`.
5. `engine/app/opencode.py`: how a step gives a task to the AI agent.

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

- Phase 1 (done): pick_file, profile_source, load_raw. No model.
- Phase 2 (done): write_contract (AI), approve_contract (you, like a chat), generate_code (AI + `dbt parse`).
- Phase 3 (done): run_pipeline (`dbt build` makes `silver.<table>`), publish (git commit on a branch
  per run in `generated-repo/`), and an Airflow DAG that builds what you merged into `main` every day.

A picture of phase 3: [docs/HOW-IT-WORKS.md §5 and §5b](docs/HOW-IT-WORKS.md).
The first build takes a few minutes (Airflow and dbt are big). On a new computer `output/`,
`generated-repo/` and the databases start empty: the Airflow DAG fails until the first run reaches `publish`.

## Where to see the results

- In the web page: click a finished step to see what it made (profile, data, contract,
  generated files, and the check result).
- On disk: `output/<table>/` (for example `output/customers/`): the contract and a small
  dbt project. A new run on the same table overwrites this folder. You can delete it any time.
- In `generated-repo/`: a separate git repo with one branch per run. Merge a branch into its `main`
  (`git -C generated-repo merge run-<id>-<table>`), and Airflow builds it from then on.
