"""
Workflows: which steps run, and in which order.

This is the "router": the type of task picks the list of steps.
To add a new workflow, add a new key with its own list of steps.
To change a step, change it here or in steps.py, in a normal PR.
"""

from .steps import (
    Step,
    check_file_picked,
    check_profile,
    check_raw_loaded,
    load_raw,
    pick_file,
    profile_source,
)

WORKFLOWS: dict[str, list[Step]] = {
    # Build a model from scratch for a new CSV file.
    "create_model": [
        Step("pick_file", run=pick_file, check=check_file_picked),
        Step("profile_source", run=profile_source, check=check_profile),
        Step("load_raw", run=load_raw, check=check_raw_loaded),
        # Phase 2 adds: write_contract (model), approve_contract (human),
        #               generate_code (model)
        # Phase 3 adds: run_pipeline (dbt), publish (git)
    ],
    # Ideas for later:
    # "update_model":     change an existing model when the CSV gets new columns
    # "incremental_load": load only new rows (deltas)
    # "full_reload":      rebuild everything from raw to silver
}


def get_steps(workflow: str) -> list[Step]:
    if workflow not in WORKFLOWS:
        raise KeyError(f"Unknown workflow: {workflow}")
    return WORKFLOWS[workflow]
