# Airflow runs the generated dbt code on a schedule.
# Version pinned, so the build does not change by itself.
FROM apache/airflow:3.4.1-python3.12

# git: the DAG takes the code from the generated repo with "git archive".
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
USER airflow

# A folder for Airflow's SQLite database. It is made here (owned by the airflow user),
# so the Docker volume mounted on it is writable for Airflow.
RUN mkdir -p /opt/airflow/state

# dbt goes into its own virtual environment, not into Airflow's Python.
# So dbt's packages and Airflow's packages cannot clash.
# The same dbt versions as in the engine (engine/requirements.txt).
RUN python -m venv /home/airflow/dbt-venv \
 && /home/airflow/dbt-venv/bin/pip install --no-cache-dir "dbt-core>=1.12,<1.13" "dbt-postgres>=1.9,<2"
