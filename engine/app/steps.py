"""
Steps: the small jobs that a workflow is made of.

Every step has two functions:
  - run(state)          does the work and returns a result (a dict).
  - check(result, state) looks at the result and says if it is good.

The check looks at the RESULT, not at HOW it was made.
So a step can be done by code, by a model (later), or by hand,
and the same check still works.

Phase 1 steps are plain code. No model is used yet.
"""

import csv
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from psycopg import sql

from .db import connect

LANDING_DIR = Path(os.environ.get("LANDING_DIR", "/landing"))


@dataclass
class CheckResult:
    ok: bool
    message: str  # short text for people: why it passed or failed


@dataclass
class Step:
    name: str
    run: Callable    # run(state) -> dict
    check: Callable  # check(result, state) -> CheckResult
    who: str = "code"        # who does the work: "code", "model" or "human"
    max_attempts: int = 3    # after this many failures we ask a human


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def to_snake_case(name: str) -> str:
    """'Customer ID' -> 'customer_id'. Safe to use as a SQL name."""
    name = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip()).strip("_").lower()
    if name and name[0].isdigit():
        name = "c_" + name  # SQL names should not start with a digit
    return name


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    """Return (header, rows). utf-8-sig removes the hidden BOM that Excel adds."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        rows = [row for row in reader if row]  # skip fully empty lines
    return header, rows


def _is_bool(v: str) -> bool:
    return v.lower() in {"true", "false", "yes", "no"}


def _is_int(v: str) -> bool:
    return re.fullmatch(r"-?\d+", v) is not None


def _is_numeric(v: str) -> bool:
    return re.fullmatch(r"-?\d+(\.\d+)?", v) is not None


def _is_date(v: str) -> bool:
    try:
        date.fromisoformat(v)
        return len(v) == 10  # only accept YYYY-MM-DD
    except ValueError:
        return False


def _is_timestamp(v: str) -> bool:
    try:
        datetime.fromisoformat(v)
        return True
    except ValueError:
        return False


# We try the types from most strict to least strict.
# The first type that fits ALL values in a column wins.
TYPE_TESTS = [
    ("boolean", _is_bool),
    ("integer", _is_int),
    ("numeric", _is_numeric),
    ("date", _is_date),
    ("timestamp", _is_timestamp),
]


def guess_type(values: list[str]) -> str:
    """Look at all values of one column and guess its SQL type."""
    filled = [v.strip() for v in values if v.strip() != ""]
    if not filled:
        return "text"
    for type_name, test in TYPE_TESTS:
        if all(test(v) for v in filled):
            return type_name
    return "text"


# ---------------------------------------------------------------------------
# Step 1: pick_file
# Find the CSV file in the landing folder.
# ---------------------------------------------------------------------------

def pick_file(state) -> dict:
    path = LANDING_DIR / state.file_name
    return {
        "file_path": str(path),
        "exists": path.exists(),
        "size_bytes": path.stat().st_size if path.exists() else 0,
    }


def check_file_picked(result, state) -> CheckResult:
    if not result["exists"]:
        return CheckResult(False, f"File not found: {result['file_path']}")
    if not result["file_path"].lower().endswith(".csv"):
        return CheckResult(False, "File is not a .csv file")
    if result["size_bytes"] == 0:
        return CheckResult(False, "File is empty")
    return CheckResult(True, f"Found file ({result['size_bytes']} bytes)")


# ---------------------------------------------------------------------------
# Step 2: profile_source
# Read the CSV and describe it: columns, guessed types, empty values.
# ---------------------------------------------------------------------------

def profile_source(state) -> dict:
    path = Path(state.artifacts["pick_file"]["file_path"])
    header, rows = read_csv(path)

    columns = []
    for i, original_name in enumerate(header):
        # Take value number i from every row (if the row is long enough).
        values = [row[i] if i < len(row) else "" for row in rows]
        filled = [v for v in values if v.strip() != ""]
        columns.append({
            "source_name": original_name,
            "column_name": to_snake_case(original_name),
            "type": guess_type(values),
            "empty_count": len(values) - len(filled),
            "example": filled[0] if filled else None,
        })

    # Rows with a different number of values than the header are "bad".
    bad_rows = [n + 2 for n, row in enumerate(rows) if len(row) != len(header)]
    # (n + 2 = line number in the file: +1 for the header, +1 because we count from 1)

    return {
        "table_name": to_snake_case(path.stem),
        "row_count": len(rows),
        "columns": columns,
        "bad_row_lines": bad_rows,
    }


def check_profile(result, state) -> CheckResult:
    names = [c["column_name"] for c in result["columns"]]
    if not names:
        return CheckResult(False, "No columns found. Does the file have a header row?")
    if "" in names:
        return CheckResult(False, "A column has an empty name")
    if len(set(names)) != len(names):
        return CheckResult(False, f"Two columns have the same name: {names}")
    if result["row_count"] == 0:
        return CheckResult(False, "File has a header but no data rows")
    if result["bad_row_lines"]:
        return CheckResult(
            False,
            f"Wrong number of values on lines {result['bad_row_lines']} "
            f"(header has {len(names)} columns)",
        )
    return CheckResult(True, f"{len(names)} columns, {result['row_count']} rows")


# ---------------------------------------------------------------------------
# Step 3: load_raw
# Copy the CSV into a table in the "raw" schema.
# In the raw layer we keep every value as TEXT, exactly as it came.
# Typed, clean tables come later in the "silver" layer.
# ---------------------------------------------------------------------------

def load_raw(state) -> dict:
    profile = state.artifacts["profile_source"]
    path = Path(state.artifacts["pick_file"]["file_path"])
    table = profile["table_name"]
    column_names = [c["column_name"] for c in profile["columns"]]

    # sql.Identifier puts names in quotes safely, so odd names cannot break SQL.
    table_id = sql.Identifier("raw", table)
    column_defs = sql.SQL(", ").join(
        sql.SQL("{} TEXT").format(sql.Identifier(name)) for name in column_names
    )

    _, rows = read_csv(path)

    with connect() as conn:
        # "create_model" builds from scratch, so we drop the old table first.
        conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(table_id))
        conn.execute(
            sql.SQL(
                "CREATE TABLE {} ({}, _source_file TEXT, _loaded_at TIMESTAMPTZ DEFAULT now())"
            ).format(table_id, column_defs)
        )
        # COPY is the fast way to load many rows into Postgres.
        copy_sql = sql.SQL("COPY {} ({}) FROM STDIN").format(
            table_id,
            sql.SQL(", ").join(sql.Identifier(n) for n in column_names + ["_source_file"]),
        )
        with conn.cursor() as cur, cur.copy(copy_sql) as copy:
            for row in rows:
                values = [v if v.strip() != "" else None for v in row]  # empty -> NULL
                copy.write_row(values + [state.file_name])

    return {"raw_table": f"raw.{table}", "rows_loaded": len(rows)}


def check_raw_loaded(result, state) -> CheckResult:
    # We do not trust the step's own number. We count the rows in the table.
    expected = state.artifacts["profile_source"]["row_count"]
    schema, table = result["raw_table"].split(".")
    with connect() as conn:
        actual = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(schema, table))
        ).fetchone()["n"]
    if actual != expected:
        return CheckResult(False, f"Table has {actual} rows, file has {expected}")
    return CheckResult(True, f"{actual} rows in {result['raw_table']}")
