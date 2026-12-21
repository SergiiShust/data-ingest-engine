"""
Workflows: which steps run, and in which order.

This is the "router": the type of task picks the list of steps.
To add a new workflow, add a new key with its own list of steps.
To change a step, change it here or in steps.py, in a normal PR.
"""

from .steps import (
    Step,
    check_code,
    check_contract,
    check_file_picked,
    check_profile,
    check_raw_loaded,
    generate_code,
    load_raw,
    pick_file,
    profile_source,
    write_contract,
)

WORKFLOWS: dict[str, list[Step]] = {
    # Build a model from scratch for a new CSV file.
    "create_model": [
        Step("pick_file", run=pick_file, check=check_file_picked),
        Step("profile_source", run=profile_source, check=check_profile),
        Step("load_raw", run=load_raw, check=check_raw_loaded),
        # Phase 2: the AI agent writes a contract, a human approves it,
        # then the agent writes the dbt code.
        Step("write_contract", run=write_contract, check=check_contract, who="model"),
        Step(
            "approve_contract",
            who="human",
            question="Please read the contract. Approve it, or send a comment to ask for a change.",
            back_to="write_contract",  # a comment = write the contract again, with your comments
        ),
        Step("generate_code", run=generate_code, check=check_code, who="model"),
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


def step_index(workflow: str, step_name: str) -> int:
    """The position of a step in its workflow. Used to go back a step."""
    names = [step.name for step in get_steps(workflow)]
    return names.index(step_name)
