"""
Context API: the single door to the data catalog.

A human asks via the web UI (REST). Another agent asks via MCP.
Both get the same answers, from the same code.

This server has two faces:
  1. A FastAPI REST API (for the web UI and simple HTTP calls).
  2. An MCP server (for AI agents, over Streamable HTTP at /mcp).

Both faces call the same functions: search_catalog, get_lineage,
ask_about_table, run_skill. The logic is in tools.py.
"""

import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware

from .tools import search_catalog, get_lineage, ask_about_table, run_skill


# --- FastAPI app (REST face) ------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield

app = FastAPI(
    title="Context API",
    description="The single door to the data catalog.",
    lifespan=lifespan,
)

# Allow the web UI (localhost:5173) to call us.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/search")
def api_search(q: str = Query(..., description="Natural language query")):
    """Vector search over info cards. 'Where is vehicle repair cost?'"""
    return search_catalog(q)


@app.get("/api/lineage/{table}")
def api_lineage(table: str):
    """Graph traversal. 'Where does silver.customers come from?'"""
    return get_lineage(table)


@app.get("/api/table/{table}")
def api_table(table: str):
    """Full info card, graph neighborhood, and entity mapping for a table."""
    return ask_about_table(table)


@app.post("/api/skill/{skill_name}")
def api_skill(skill_name: str, params: Optional[dict] = None):
    """Run a skill from the skills library."""
    return run_skill(skill_name, params or {})
