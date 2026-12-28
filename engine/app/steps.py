"""
Steps: the small jobs that a workflow is made of.

Every step has two functions:
  - run(state)          does the work and returns a result (a dict).
  - check(result, state) looks at the result and says if it is good.

The check looks at the RESULT, not at HOW it was made.
So a step can be done by code, by a model, or by hand,
and the same check still works.

Phase 1 steps (pick_file, profile_source, load_raw) are plain code.
Phase 2 steps (write_contract, generate_code) ask the AI agent (OpenCode)
to write files. Their checks are still plain code.
A human step (approve_contract) has no run or check: the human's answer is the check.
The human can approve, or send a comment; a comment sends the run back one step.
Phase 3 steps (run_pipeline, publish) are plain code again: dbt builds the table,
then git saves the code.
"""

import csv
import json
import os
import subprocess
import re
import shutil
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml
from psycopg import sql

from .db import connect_warehouse
from .opencode import ask_agent
from .knowledge import find_graph_problems, write_to_neo4j
from .vectors import write_to_qdrant

LANDING_DIR = Path(os.environ.get("LANDING_DIR", "/landing"))
# Generated code goes here: one folder per table, for example /output/customers/
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/output"))


@dataclass
class CheckResult:
    ok: bool
    message: str  # short text for people: why it passed or failed


@dataclass
class Step:
    name: str
    run: Callable | None = None    # run(state) -> dict  (None for a human step)
    check: Callable | None = None  # check(result, state) -> CheckResult  (None for a human step)
    who: str = "code"        # who does the work: "code", "model" or "human"
    max_attempts: int = 3    # after this many failures we ask a human
    # Only for human steps:
    question: str | None = None  # what we ask the human
    back_to: str | None = None   # on a comment, the run goes back to this step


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

    with connect_warehouse() as conn:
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
    with connect_warehouse() as conn:
        actual = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(schema, table))
        ).fetchone()["n"]
    if actual != expected:
        return CheckResult(False, f"Table has {actual} rows, file has {expected}")
    return CheckResult(True, f"{actual} rows in {result['raw_table']}")


# ===========================================================================
# Phase 2: the AI agent writes a contract and dbt code.
# The agent only writes files. Code below reads the files and checks them.
# ===========================================================================

# Types that a contract may use. They are all real Postgres types.
KNOWN_TYPES = {"text", "integer", "bigint", "numeric", "boolean", "date", "timestamp"}


def table_folder(state) -> Path:
    """The folder for one table's generated files, for example /output/customers."""
    return OUTPUT_DIR / state.artifacts["profile_source"]["table_name"]


def read_text(path: Path) -> str | None:
    """The file's text, or None if the file is not there."""
    return path.read_text() if path.exists() else None


# ---------------------------------------------------------------------------
# Step 4: write_contract (model)
# The agent writes contract.yml: table, columns, types, primary key, nullable.
# ---------------------------------------------------------------------------

CONTRACT_TASK = """\
You are a data engineer. Write a data contract for one source table.

Write exactly ONE file: contract.yml, in the current folder. Do not create other files.

The data is in the Postgres table raw.{table}. All its columns are TEXT,
and empty values are NULL. This is the profile of the source CSV file (JSON):

{profile}

contract.yml must be YAML with exactly this shape:

table: {table}
source: raw.{table}
description: <one sentence about the table>
primary_key: <the column name that is unique for every row>
columns:
  - name: <column_name, exactly as in the profile>
    type: <one of: {types}>
    nullable: <true or false>
    description: <short text>

Rules:
- List EVERY column from the profile, with the same column_name. Add no other columns.
- Use the guessed type from the profile, unless you have a good reason not to.
- The primary_key column must have nullable: false.
- nullable: false only for columns with empty_count 0.
"""

FEEDBACK_TASK = """
A human reviewed your contract and asked for changes.
Their comments, oldest first (the last one is new; the earlier ones still apply):

{comments}

Your current contract is:

{previous}

Write a new contract.yml that follows ALL the comments and still follows the rules above.
"""


def write_contract(state) -> dict:
    profile = state.artifacts["profile_source"]
    folder = table_folder(state)
    contract_path = folder / "contract.yml"

    # Delete the old file first. So the check can never see an old contract
    # by mistake when the agent did not write a new one.
    folder.mkdir(parents=True, exist_ok=True)
    contract_path.unlink(missing_ok=True)

    task = CONTRACT_TASK.format(
        table=profile["table_name"],
        profile=json.dumps(profile, indent=2),
        types=", ".join(sorted(KNOWN_TYPES)),
    )
    # If the human sent comments, add all of them (and the current contract) to the task.
    comments = (state.artifacts.get("approve_contract") or {}).get("comments", [])
    if comments:
        task += FEEDBACK_TASK.format(
            comments="\n".join(f"{n}. {c}" for n, c in enumerate(comments, start=1)),
            previous=state.artifacts["write_contract"]["contract_yaml"],
        )

    reply = ask_agent(folder, task, title=f"write_contract {profile['table_name']}")
    return {
        "contract_path": str(contract_path),
        "contract_yaml": read_text(contract_path),  # None if the agent wrote nothing
        "agent_reply": reply[:2000],                # only for people to read
    }


def check_contract(result, state) -> CheckResult:
    profile = state.artifacts["profile_source"]

    # 1. The file is there and is valid YAML.
    if result["contract_yaml"] is None:
        return CheckResult(False, "The agent did not write contract.yml")
    try:
        contract = yaml.safe_load(result["contract_yaml"])
    except yaml.YAMLError as error:
        return CheckResult(False, f"contract.yml is not valid YAML: {error}")
    if not isinstance(contract, dict) or not isinstance(contract.get("columns"), list):
        return CheckResult(False, "contract.yml needs a 'columns' list")

    # The info card needs the description later (step 8). Check it now, while the
    # agent can still fix it.
    description = contract.get("description")
    if not isinstance(description, str) or not description.strip():
        return CheckResult(False, "contract.yml needs a 'description' of the table")

    # 2. The right table, and the same columns as the CSV file (no more, no less).
    if contract.get("table") != profile["table_name"]:
        return CheckResult(False, f"table should be '{profile['table_name']}'")
    columns = contract["columns"]
    names = [c.get("name") for c in columns if isinstance(c, dict)]
    expected = [c["column_name"] for c in profile["columns"]]
    missing = sorted(set(expected) - set(names))
    extra = sorted(set(names) - set(expected))
    if missing or extra or len(names) != len(expected):
        return CheckResult(False, f"Columns do not match the CSV. Missing: {missing}, extra: {extra}")

    # 3. Every column has a known type and a true/false nullable.
    for column in columns:
        if column.get("type") not in KNOWN_TYPES:
            return CheckResult(False, f"Column {column['name']}: unknown type {column.get('type')!r}")
        if not isinstance(column.get("nullable"), bool):
            return CheckResult(False, f"Column {column['name']}: nullable must be true or false")

    # 4. A primary key is set, and it is one of the columns.
    key = contract.get("primary_key")
    if key not in names:
        return CheckResult(False, f"primary_key {key!r} is not one of the columns")

    # 5. Check the contract against the REAL data in the raw table.
    #    We do not trust the agent: we ask Postgres.
    problems = check_contract_against_data(contract, f"raw.{profile['table_name']}")
    if problems:
        return CheckResult(False, "Contract does not fit the data: " + "; ".join(problems))

    return CheckResult(True, f"Contract OK: {len(columns)} columns, primary key {key}")


def check_contract_against_data(contract: dict, raw_table: str) -> list[str]:
    """Return a list of problems. An empty list means the contract fits the data."""
    schema, table = raw_table.split(".")
    table_id = sql.Identifier(schema, table)
    problems = []
    with connect_warehouse() as conn:
        for column in contract["columns"]:
            col = sql.Identifier(column["name"])
            # pg_input_is_valid('abc', 'integer') is false: the value cannot be cast.
            row = conn.execute(
                sql.SQL(
                    "SELECT count(*) FILTER (WHERE {c} IS NOT NULL"
                    "                        AND NOT pg_input_is_valid({c}, %s)) AS bad_values,"
                    "       count(*) FILTER (WHERE {c} IS NULL) AS nulls"
                    "  FROM {t}"
                ).format(c=col, t=table_id),
                (column["type"],),
            ).fetchone()
            if row["bad_values"]:
                problems.append(f"{row['bad_values']} values in {column['name']} are not {column['type']}")
            if not column["nullable"] and row["nulls"]:
                problems.append(f"{column['name']} is nullable: false, but has {row['nulls']} empty values")

        # The primary key must be unique.
        key = sql.Identifier(contract["primary_key"])
        row = conn.execute(
            sql.SQL("SELECT count(*) AS n, count(DISTINCT {k}) AS n_distinct FROM {t}").format(
                k=key, t=table_id
            )
        ).fetchone()
        if row["n"] != row["n_distinct"]:
            problems.append(f"primary key {contract['primary_key']} is not unique")
    return problems


# ---------------------------------------------------------------------------
# Step 6: generate_code (model)
# The engine writes the fixed dbt files (project, connection, source).
# The agent writes the parts that need thinking: the model SQL and its tests.
# ---------------------------------------------------------------------------

CODE_TASK = """\
You are a data engineer. This folder is a dbt project (dbt Core, Postgres).
The files dbt_project.yml, profiles.yml, models/sources.yml and contract.yml already exist.
Do NOT change them.

Write exactly TWO files:

1. models/{table}.sql
   A dbt model that selects from {{{{ source('raw', '{table}') }}}}
   and casts every column to the type in the contract, for example
   cast(customer_id as integer) as customer_id.
   Select only the columns in the contract, with the same names.

2. models/schema.yml
   version: 2, with one model named {table}. List every column with its description.
   Add data_tests: unique and not_null on the primary key ({key}),
   and not_null on every column with nullable: false.

The approved contract (contract.yml):

{contract}
"""


def generate_code(state) -> dict:
    contract_yaml = state.artifacts["write_contract"]["contract_yaml"]
    contract = yaml.safe_load(contract_yaml)
    table = contract["table"]
    folder = table_folder(state)
    models = folder / "models"
    models.mkdir(parents=True, exist_ok=True)

    # Fixed files: plain code writes them, so the agent cannot get them wrong.
    write_dbt_project_files(folder, table)

    # Delete the agent's old files, so the check never sees an old version.
    sql_path = models / f"{table}.sql"
    schema_path = models / "schema.yml"
    sql_path.unlink(missing_ok=True)
    schema_path.unlink(missing_ok=True)

    task = CODE_TASK.format(table=table, key=contract["primary_key"], contract=contract_yaml)
    reply = ask_agent(folder, task, title=f"generate_code {table}")
    return {
        "folder": str(folder),
        "model_sql": read_text(sql_path),
        "schema_yml": read_text(schema_path),
        "agent_reply": reply[:2000],
    }


def write_dbt_project_files(folder: Path, table: str) -> None:
    """The dbt files that are always the same. Only the table name changes."""
    dbt_project = {
        "name": table,
        "version": "1.0",
        "profile": "warehouse",
        "model-paths": ["models"],
        # Every model becomes a real table (not a view).
        "models": {table: {"+materialized": "table"}},
    }
    # How dbt connects to the warehouse (the "warehouse" container, not the engine's database).
    # The tables go to the "silver" schema.
    # The password comes from an environment variable, so it is not in the file.
    profiles = {
        "warehouse": {
            "target": "dev",
            "outputs": {
                "dev": {
                    "type": "postgres",
                    "host": "warehouse",
                    "port": 5432,
                    "user": "engine",
                    "password": "{{ env_var('DBT_PASSWORD') }}",
                    "dbname": "warehouse",
                    "schema": "silver",
                    "threads": 1,
                }
            },
        }
    }
    # The raw table is a dbt "source": data that dbt reads but does not build.
    sources = {
        "version": 2,
        "sources": [{"name": "raw", "schema": "raw", "tables": [{"name": table}]}],
    }
    (folder / "dbt_project.yml").write_text(yaml.safe_dump(dbt_project, sort_keys=False))
    (folder / "profiles.yml").write_text(yaml.safe_dump(profiles, sort_keys=False))
    (folder / "models" / "sources.yml").write_text(yaml.safe_dump(sources, sort_keys=False))


def check_code(result, state) -> CheckResult:
    contract = yaml.safe_load(state.artifacts["write_contract"]["contract_yaml"])
    table, key = contract["table"], contract["primary_key"]

    # 1. Both files are there.
    if result["model_sql"] is None:
        return CheckResult(False, f"The agent did not write models/{table}.sql")
    if result["schema_yml"] is None:
        return CheckResult(False, "The agent did not write models/schema.yml")

    # 2. Every contract column is in the SQL.
    missing = [c["name"] for c in contract["columns"] if c["name"] not in result["model_sql"]]
    if missing:
        return CheckResult(False, f"Columns missing in {table}.sql: {missing}")

    # 3. The tests: unique and not_null on the primary key.
    try:
        schema = yaml.safe_load(result["schema_yml"])
        model = next(m for m in schema["models"] if m["name"] == table)
        key_column = next(c for c in model["columns"] if c["name"] == key)
    except (yaml.YAMLError, KeyError, TypeError, StopIteration):
        return CheckResult(False, f"schema.yml must have model '{table}' with column '{key}'")
    # dbt accepts "data_tests" (new name) and "tests" (old name).
    tests = key_column.get("data_tests") or key_column.get("tests") or []
    test_names = {t if isinstance(t, str) else next(iter(t)) for t in tests}
    if not {"unique", "not_null"} <= test_names:
        return CheckResult(False, f"Primary key {key} needs the tests unique and not_null")

    # 4. dbt itself reads the whole project. If it can parse it, the code is valid dbt.
    folder = result["folder"]
    parse = subprocess.run(
        ["dbt", "parse", "--no-use-colors", "--project-dir", folder, "--profiles-dir", folder],
        capture_output=True, text=True, timeout=300,
    )
    if parse.returncode != 0:
        last_lines = " | ".join(parse.stdout.strip().splitlines()[-5:])
        return CheckResult(False, f"dbt parse failed: {last_lines}")

    return CheckResult(True, f"dbt parse OK: models/{table}.sql + tests on {key}")


# ===========================================================================
# Phase 3: run the generated code, then save it in a git repository.
# Both steps are plain code. No AI model here.
# ===========================================================================

# Postgres names for the contract types, as information_schema shows them.
# We use it to check that the silver table really has the contract's types.
POSTGRES_TYPE_NAMES = {
    "text": "text",
    "integer": "integer",
    "bigint": "bigint",
    "numeric": "numeric",
    "boolean": "boolean",
    "date": "date",
    "timestamp": "timestamp without time zone",
}


# ---------------------------------------------------------------------------
# Step 7: run_pipeline
# dbt builds silver.<table> from raw.<table> and runs the tests.
# ---------------------------------------------------------------------------

def run_pipeline(state) -> dict:
    folder = Path(state.artifacts["generate_code"]["folder"])
    table = state.artifacts["profile_source"]["table_name"]

    # dbt writes what happened to target/run_results.json.
    # Delete the old one first, so we never read the result of an older build.
    results_path = folder / "target" / "run_results.json"
    results_path.unlink(missing_ok=True)

    # "dbt build" = build the model (a table in schema silver), then run its tests.
    build = subprocess.run(
        ["dbt", "build", "--no-use-colors", "--project-dir", str(folder), "--profiles-dir", str(folder)],
        capture_output=True, text=True, timeout=600,
    )

    # One line per model and test: its name and its status (success, pass, fail, error, ...).
    nodes = []
    if results_path.exists():
        for node in json.loads(results_path.read_text())["results"]:
            nodes.append({"name": node["unique_id"], "status": node["status"]})

    return {
        "silver_table": f"silver.{table}",
        "exit_code": build.returncode,                         # 0 = dbt says all good
        "nodes": nodes,
        "log_tail": "\n".join(build.stdout.strip().splitlines()[-15:]),  # for people to read
    }


def check_pipeline(result, state) -> CheckResult:
    contract = yaml.safe_load(state.artifacts["write_contract"]["contract_yaml"])

    # 1. dbt itself says the build and all tests passed.
    bad = [n["name"] for n in result["nodes"] if n["status"] not in ("success", "pass")]
    if result["exit_code"] != 0 or bad or not result["nodes"]:
        last_lines = " | ".join(result["log_tail"].splitlines()[-5:])
        return CheckResult(False, f"dbt build failed. Not OK: {bad}. Log: {last_lines}")

    # 2. We do not only trust dbt. We look at the real silver table:
    #    it has the same number of rows as the raw table ...
    schema, table = result["silver_table"].split(".")
    raw = state.artifacts["load_raw"]["raw_table"].split(".")
    with connect_warehouse() as conn:
        silver_rows = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(schema, table))
        ).fetchone()["n"]
        raw_rows = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(*raw))
        ).fetchone()["n"]
        # ... and every column has the type from the contract.
        db_types = {
            row["column_name"]: row["data_type"]
            for row in conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns"
                " WHERE table_schema = %s AND table_name = %s",
                (schema, table),
            ).fetchall()
        }
    if silver_rows != raw_rows:
        return CheckResult(False, f"{result['silver_table']} has {silver_rows} rows, raw has {raw_rows}")
    for column in contract["columns"]:
        want = POSTGRES_TYPE_NAMES[column["type"]]
        got = db_types.get(column["name"])
        if got != want:
            return CheckResult(False, f"Column {column['name']} is {got!r} in silver, contract says {want!r}")

    tests = sum(1 for n in result["nodes"] if n["name"].startswith("test."))
    return CheckResult(
        True, f"dbt build OK: {result['silver_table']} has {silver_rows} rows, {tests} tests passed"
    )


# ---------------------------------------------------------------------------
# Step 8: harvest_metadata (phase 5)
# Read the contract and write info_card.yml.
# It runs before publish, so the info card is in the commit.
# ---------------------------------------------------------------------------

def harvest_metadata(state) -> dict:
    contract = yaml.safe_load(state.artifacts["write_contract"]["contract_yaml"])
    table = contract["table"]
    folder = table_folder(state)

    # Build the info card from data we already have.
    info_card = {
        "table": table,
        "description": contract.get("description", ""),
        "intent": f"Ingest and type the data from {state.file_name}.",
        "source": f"landing/{state.file_name}",
        "layer": "silver",
        "freshness": "on-demand (engine run)",
        "primary_key": contract["primary_key"],
        "entity": table,  # simple mapping: table name = entity name
        "related_tables": [],
        "columns": [],
    }
    for col in contract["columns"]:
        info_card["columns"].append({
            "name": col["name"],
            "type": col["type"],
            "nullable": col["nullable"],
            "entity_attribute": f"{table}.{col['name']}",
            "description": col.get("description", ""),
        })

    # Write the info card to the output folder.
    card_path = folder / "info_card.yml"
    card_path.write_text(yaml.safe_dump(info_card, sort_keys=False, allow_unicode=True))

    return {
        "card_path": str(card_path),
        "card_yaml": card_path.read_text(),
        "table": table,
    }


def check_harvest(result, state) -> CheckResult:
    # The file is there and has the required fields.
    if not result.get("card_yaml"):
        return CheckResult(False, "info_card.yml was not written")
    try:
        card = yaml.safe_load(result["card_yaml"])
    except yaml.YAMLError as error:
        return CheckResult(False, f"info_card.yml is not valid YAML: {error}")

    required = ["table", "description", "source", "layer", "primary_key", "columns"]
    missing = [f for f in required if not card.get(f)]
    if missing:
        return CheckResult(False, f"info_card.yml is missing: {missing}")

    contract = yaml.safe_load(state.artifacts["write_contract"]["contract_yaml"])
    if len(card["columns"]) != len(contract["columns"]):
        return CheckResult(False, "info_card.yml has the wrong number of columns")

    return CheckResult(True, f"Info card written for {card['table']}")


# ---------------------------------------------------------------------------
# Step 9: publish
# Save the generated code in a separate local git repository.
# Each run gets its own branch: a "pretend pull request".
# ---------------------------------------------------------------------------

# The git repository for generated code. On your computer it is ./generated-repo.
REPO_DIR = Path(os.environ.get("REPO_DIR", "/repo"))
# Files that dbt makes when it runs. They are not code, so we do not commit them.
REPO_GITIGNORE = "target/\nlogs/\n"


def git(*args: str) -> str:
    """Run one git command in the repo and return its output. Raises on an error."""
    command = [
        "git", "-C", str(REPO_DIR),
        # The folder belongs to your user on the computer, but the engine runs as root.
        # Without this, git refuses to work in it ("dubious ownership").
        "-c", f"safe.directory={REPO_DIR}",
        # Who the commits are from.
        "-c", "user.name=Data Ingest Engine",
        "-c", "user.email=engine@localhost",
        *args,
    ]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def make_repo_if_missing() -> None:
    """The first time: make the repo with one commit on main (a .gitignore)."""
    REPO_DIR.mkdir(parents=True, exist_ok=True)
    if (REPO_DIR / ".git").exists():
        return
    git("init", "--initial-branch=main")
    (REPO_DIR / ".gitignore").write_text(REPO_GITIGNORE)
    git("add", ".gitignore")
    git("commit", "-m", "Start the repository for generated code")


def publish(state) -> dict:
    table = state.artifacts["profile_source"]["table_name"]
    source = Path(state.artifacts["generate_code"]["folder"])
    branch = f"run-{state.id}-{table}"

    make_repo_if_missing()
    # Start the branch from main. -B: if the branch is there from an earlier try, start it again.
    git("checkout", "main")
    git("checkout", "-B", branch)

    # Put a fresh copy of the table's folder in the repo: <repo>/<table>/.
    # Delete the old copy first, so files the agent no longer writes do not stay.
    target = REPO_DIR / table
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("target", "logs"))

    git("add", "--all", table)
    git("commit", "--allow-empty", "-m", f"{table}: contract and dbt code (run {state.id})")
    commit = git("rev-parse", "HEAD")
    files = git("show", "--name-only", "--format=", commit).splitlines()

    # Go back to main, so the next run starts from a clean place.
    git("checkout", "main")
    return {"repo": str(REPO_DIR), "branch": branch, "commit": commit, "files": files}


def check_published(result, state) -> CheckResult:
    table = state.artifacts["profile_source"]["table_name"]
    branch, commit = result["branch"], result["commit"]

    # 1. The branch is there and points at our commit.
    try:
        tip = git("rev-parse", f"refs/heads/{branch}")
    except RuntimeError:
        return CheckResult(False, f"Branch {branch} is not in the repo")
    if tip != commit:
        return CheckResult(False, f"Branch {branch} points at {tip[:8]}, not at our commit {commit[:8]}")

    # 2. The commit has the files we need, and the contract in it is the approved one.
    #    "git show <commit>:<path>" reads a file as it is IN the commit, not on disk.
    for path in [f"{table}/contract.yml", f"{table}/info_card.yml",
                 f"{table}/models/{table}.sql", f"{table}/models/schema.yml"]:
        try:
            git("cat-file", "-e", f"{commit}:{path}")
        except RuntimeError:
            return CheckResult(False, f"{path} is not in commit {commit[:8]}")
    committed = git("show", f"{commit}:{table}/contract.yml")
    approved = state.artifacts["write_contract"]["contract_yaml"]
    if committed.strip() != approved.strip():
        return CheckResult(False, "The committed contract.yml is not the approved one")

    return CheckResult(True, f"Committed {commit[:8]} on branch {branch}")


# ===========================================================================
# Phase 5: knowledge graph and vector index.
# Two steps that turn the info card (step 8) into searchable knowledge.
# ===========================================================================

# ---------------------------------------------------------------------------
# Step 10: build_knowledge
# Create/update nodes and edges in Neo4j for this table.
# ---------------------------------------------------------------------------

def build_knowledge(state) -> dict:
    card = yaml.safe_load(state.artifacts["harvest_metadata"]["card_yaml"])
    profile = state.artifacts["profile_source"]
    table = card["table"]

    # write_to_neo4j creates the nodes and edges. It returns a summary.
    summary = write_to_neo4j(card, profile)
    return {
        "table": table,
        "nodes_created": summary["nodes_created"],
        "edges_created": summary["edges_created"],
    }


def check_knowledge(result, state) -> CheckResult:
    # Read the graph back. We do not count new nodes: on a second run of the
    # same table everything is already there, so 0 new nodes is fine.
    card = yaml.safe_load(state.artifacts["harvest_metadata"]["card_yaml"])
    problems = find_graph_problems(card)
    if problems:
        return CheckResult(False, "Knowledge graph is not right: " + "; ".join(problems))
    return CheckResult(
        True,
        f"Knowledge graph OK for {result['table']}: "
        f"{result['nodes_created']} new nodes, {result['edges_created']} new edges",
    )


# ---------------------------------------------------------------------------
# Step 11: build_vectors
# Embed the info card into Qdrant for vector search.
# ---------------------------------------------------------------------------

def build_vectors(state) -> dict:
    card = yaml.safe_load(state.artifacts["harvest_metadata"]["card_yaml"])
    table = card["table"]

    # write_to_qdrant embeds the info card and stores it. Returns a summary.
    summary = write_to_qdrant(card)
    return {
        "table": table,
        "points_upserted": summary["points_upserted"],
    }


def check_vectors(result, state) -> CheckResult:
    if result["points_upserted"] == 0:
        return CheckResult(False, "No vectors were written to Qdrant")
    return CheckResult(
        True,
        f"Vector index: {result['points_upserted']} points for {result['table']}",
    )
