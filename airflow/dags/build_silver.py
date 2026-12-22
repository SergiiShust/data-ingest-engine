"""
DAG build_silver: build all silver tables from the code that is merged into main.

Where the code comes from:
  The engine's publish step commits each run's code on its own branch in generated-repo/
  (a pretend pull request). Only code that YOU merged into main is built here.
  "git archive main" takes the files exactly as they are in main, so a branch
  that is not merged, or the files on disk, are never used.

What it does:
  1. export_main:  copy the code from main into a fresh folder for this DAG run.
  2. dbt_build:    for every table folder (a small dbt project), run "dbt build":
                   build silver.<table> from raw.<table>, then run the tests.
"""

from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# A fresh folder for every DAG run, so an old copy is never built by mistake.
BUILD_DIR = "/tmp/build/{{ run_id | replace(':', '_') | replace('+', '_') }}"

with DAG(
    dag_id="build_silver",
    description="dbt build for every table that is merged into main in the generated repo",
    schedule="@daily",          # once a day; you can also press "Trigger" in the UI
    start_date=datetime(2026, 12, 1),
    catchup=False,              # do not run the missed days from the past
    tags=["dbt"],
) as dag:

    # The repo folder belongs to your user on the computer; Airflow runs as another user.
    # safe.directory tells git that this is OK.
    export_main = BashOperator(
        task_id="export_main",
        bash_command=f"""
            set -e
            rm -rf {BUILD_DIR} && mkdir -p {BUILD_DIR}
            git -c safe.directory=/repo -C /repo archive main | tar -x -C {BUILD_DIR}
            echo "Code from main, commit $(git -c safe.directory=/repo -C /repo rev-parse --short main):"
            ls {BUILD_DIR}
        """,
    )

    # Every folder with a dbt_project.yml is one table. Build them one after the other.
    # If one fails, the others are still built, and the task fails at the end.
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=f"""
            failed=""
            found=0
            for project in {BUILD_DIR}/*/dbt_project.yml; do
                [ -e "$project" ] || continue
                folder=$(dirname "$project")
                found=$((found + 1))
                echo "=== dbt build: $(basename "$folder") ==="
                /home/airflow/dbt-venv/bin/dbt build --no-use-colors \
                    --project-dir "$folder" --profiles-dir "$folder" \
                    || failed="$failed $(basename "$folder")"
            done
            if [ "$found" -eq 0 ]; then
                echo "No tables in main yet. Merge a run's branch first, for example:"
                echo "  git -C generated-repo merge run-18-customers"
            fi
            if [ -n "$failed" ]; then
                echo "dbt build failed for:$failed"
                exit 1
            fi
            rm -rf {BUILD_DIR}
        """,
    )

    export_main >> dbt_build
