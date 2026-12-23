"""
Run state: read and write one row of engine.runs.

The engine never "remembers" anything between calls.
Every time it does work, it loads the state from the table first,
and saves it back at the end.
"""

from dataclasses import dataclass, field

from psycopg.types.json import Jsonb

from .db import connect_engine_db


@dataclass
class RunState:
    id: int
    workflow: str
    file_name: str
    step_index: int
    attempts: int
    status: str
    question: str | None = None
    # Results of finished steps, saved by step name.
    # Example: {"profile_source": {"row_count": 12, "columns": [...]}}
    artifacts: dict = field(default_factory=dict)


COLUMNS = "id, workflow, file_name, step_index, attempts, status, question, artifacts"


def create_run(workflow: str, file_name: str) -> RunState:
    """Add a new run. It starts at step 0 with status "running"."""
    with connect_engine_db() as conn:
        row = conn.execute(
            f"INSERT INTO engine.runs (workflow, file_name) VALUES (%s, %s) RETURNING {COLUMNS}",
            (workflow, file_name),
        ).fetchone()
    return RunState(**row)


def load_state(run_id: int) -> RunState:
    """Read one run from the table. Fails if the run does not exist."""
    with connect_engine_db() as conn:
        row = conn.execute(
            f"SELECT {COLUMNS} FROM engine.runs WHERE id = %s", (run_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f"Run {run_id} not found")
    return RunState(**row)


def save_state(state: RunState) -> None:
    """Write the whole state back to its row."""
    with connect_engine_db() as conn:
        conn.execute(
            """
            UPDATE engine.runs
               SET step_index = %s, attempts = %s, status = %s,
                   question = %s, artifacts = %s, updated_at = now()
             WHERE id = %s
            """,
            (
                state.step_index,
                state.attempts,
                state.status,
                state.question,
                Jsonb(state.artifacts),
                state.id,
            ),
        )


def list_runs() -> list[dict]:
    """All runs, newest first. Used by the web UI."""
    with connect_engine_db() as conn:
        return conn.execute(
            f"SELECT {COLUMNS}, created_at, updated_at FROM engine.runs ORDER BY id DESC"
        ).fetchall()


def log_event(run_id: int, step_name: str, attempt: int, ok: bool, message: str) -> None:
    """Write one line to the history log."""
    with connect_engine_db() as conn:
        conn.execute(
            """
            INSERT INTO engine.run_events (run_id, step_name, attempt, ok, message)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (run_id, step_name, attempt, ok, message),
        )


def list_events(run_id: int) -> list[dict]:
    """History of one run, oldest first."""
    with connect_engine_db() as conn:
        return conn.execute(
            """
            SELECT step_name, attempt, ok, message, created_at
              FROM engine.run_events WHERE run_id = %s ORDER BY id
            """,
            (run_id,),
        ).fetchall()
