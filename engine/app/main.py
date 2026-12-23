"""
HTTP API for the web UI. Only thin wrappers: the real logic is in engine.py.

Open http://localhost:8000/docs to try every endpoint in the browser.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from psycopg import sql
from pydantic import BaseModel

from . import engine, state
from .db import connect_warehouse, init_db
from .steps import LANDING_DIR
from .workflows import WORKFLOWS


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # make sure our tables exist before we take requests
    yield


app = FastAPI(title="Data Ingest Engine", lifespan=lifespan)


class NewRun(BaseModel):
    workflow: str
    file_name: str


class Answer(BaseModel):
    action: str                 # "retry", "cancel", "approve" or "comment"
    comment: str | None = None  # the text, for "comment"


@app.get("/api/files")
def list_files():
    """CSV files waiting in the landing folder."""
    return sorted(p.name for p in LANDING_DIR.glob("*.csv"))


@app.get("/api/workflows")
def list_workflows():
    """Each workflow with its steps: the name, and who does the work."""
    return {
        name: [{"name": s.name, "who": s.who} for s in steps]
        for name, steps in WORKFLOWS.items()
    }


@app.get("/api/runs")
def list_runs():
    return state.list_runs()


@app.post("/api/runs")
def create_run(body: NewRun):
    if body.workflow not in WORKFLOWS:
        raise HTTPException(400, f"Unknown workflow: {body.workflow}")
    return state.create_run(body.workflow, body.file_name)


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    try:
        run = state.load_state(run_id)
    except KeyError:
        raise HTTPException(404, "Run not found")
    return {"run": run, "events": state.list_events(run_id)}


@app.post("/api/runs/{run_id}/advance")
def advance(run_id: int):
    """Do one step attempt."""
    return engine.advance(run_id)


@app.post("/api/runs/{run_id}/run")
def run_until_stop(run_id: int):
    """Keep going until done, or until a human is needed."""
    return engine.run_until_stop(run_id)


@app.post("/api/runs/{run_id}/answer")
def answer(run_id: int, body: Answer):
    try:
        return engine.answer(run_id, body.action, body.comment)
    except ValueError as error:
        raise HTTPException(400, str(error))


@app.get("/api/runs/{run_id}/preview")
def preview(run_id: int, layer: str = "raw"):
    """First 20 rows of the raw table (layer=raw) or the silver table (layer=silver) of this run."""
    run = state.load_state(run_id)
    # The step that made the table, and the name of the field with the table name.
    made_by = {"raw": ("load_raw", "raw_table"), "silver": ("run_pipeline", "silver_table")}
    if layer not in made_by:
        raise HTTPException(400, "layer must be raw or silver")
    step, field = made_by[layer]
    result = run.artifacts.get(step)
    if not result:
        return []
    schema, table = result[field].split(".")
    with connect_warehouse() as conn:
        return conn.execute(
            sql.SQL("SELECT * FROM {} LIMIT 20").format(sql.Identifier(schema, table))
        ).fetchall()
