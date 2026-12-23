"""
Database helpers.

We use TWO Postgres databases, each in its own container, for two different jobs:
  1. engine-db: the engine's own memory. Schema "engine": the state of each run.
  2. warehouse: the data. Schema "raw" (CSV rows as text) and "silver" (typed tables, made by dbt).

They are kept apart on purpose: the engine's memory is not data, and the warehouse
could later be a different database (for example Snowflake) without touching the engine.
"""

import os

import psycopg
from psycopg.rows import dict_row

ENGINE_DB_URL = os.environ.get(
    "ENGINE_DB_URL", "postgresql://engine:engine@localhost:5434/engine"
)
WAREHOUSE_URL = os.environ.get(
    "WAREHOUSE_URL", "postgresql://engine:engine@localhost:5433/warehouse"
)


def connect_engine_db():
    """Open a connection to the engine's memory (run state).
    Each row comes back as a dict, like {"id": 1}."""
    return psycopg.connect(ENGINE_DB_URL, autocommit=True, row_factory=dict_row)


def connect_warehouse():
    """Open a connection to the warehouse (raw and silver tables)."""
    return psycopg.connect(WAREHOUSE_URL, autocommit=True, row_factory=dict_row)


# The engine's own tables, in engine-db. "IF NOT EXISTS" makes this safe to run on every start.
ENGINE_SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS engine;

-- One row = one run of a workflow for one file.
-- This row IS the state machine's memory. Nothing is kept in Python memory.
CREATE TABLE IF NOT EXISTS engine.runs (
    id          SERIAL PRIMARY KEY,
    workflow    TEXT NOT NULL,                 -- for example "create_model"
    file_name   TEXT NOT NULL,                 -- CSV file in the landing folder
    step_index  INT  NOT NULL DEFAULT 0,       -- which step runs next (0 = first)
    attempts    INT  NOT NULL DEFAULT 0,       -- failed tries of the current step
    status      TEXT NOT NULL DEFAULT 'running',
                -- running | waiting_for_human | done | cancelled
    question    TEXT,                          -- what we ask the human, if stuck
    artifacts   JSONB NOT NULL DEFAULT '{}',   -- results of finished steps
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A history log: one row per step attempt. Only for people to read.
CREATE TABLE IF NOT EXISTS engine.run_events (
    id          SERIAL PRIMARY KEY,
    run_id      INT NOT NULL REFERENCES engine.runs(id),
    step_name   TEXT NOT NULL,
    attempt     INT  NOT NULL,
    ok          BOOLEAN NOT NULL,
    message     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def init_db():
    """Create the schemas and tables if they are not there yet.
    The warehouse only needs the "raw" schema. dbt makes "silver" itself."""
    with connect_engine_db() as conn:
        conn.execute(ENGINE_SCHEMA_SQL)
    with connect_warehouse() as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
