"""
Database helpers.

We use ONE Postgres database for two jobs:
  1. Schema "engine": the engine's own memory (the state of each run).
  2. Schema "raw":    the data we load from CSV files (our pretend warehouse).
Later we will add a "silver" schema for clean, typed tables.
"""

import os

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://engine:engine@localhost:5432/warehouse"
)


def connect():
    """Open a new connection. Each row comes back as a dict, like {"id": 1}."""
    return psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row)


# The engine's own tables. "IF NOT EXISTS" makes this safe to run on every start.
SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS engine;
CREATE SCHEMA IF NOT EXISTS raw;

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
    """Create the schemas and tables if they are not there yet."""
    with connect() as conn:
        conn.execute(SCHEMA_SQL)
