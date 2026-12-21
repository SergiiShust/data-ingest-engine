"""
The engine: the state machine loop.

One call to advance() does exactly ONE step attempt:

    1. read the state from the table
    2. run the current step
    3. check the result
    4. write the state back

Then it stops. Nothing stays in memory. The next call starts from step 1 again.
This is why the engine cannot "forget" where it is, and cannot loop forever:
after max_attempts failures it stops and asks a human.
"""

from .state import RunState, load_state, log_event, save_state
from .steps import CheckResult
from .workflows import get_steps


def advance(run_id: int) -> RunState:
    # 1. Read the state.
    state = load_state(run_id)
    if state.status != "running":
        return state  # done, cancelled, or waiting for a human: nothing to do

    steps = get_steps(state.workflow)
    step = steps[state.step_index]
    attempt = state.attempts + 1

    # 2. Run the step, and 3. check the result.
    # If the step crashes, we count it as a failed try, not as an engine crash.
    try:
        result = step.run(state)
        check = step.check(result, state)
    except Exception as error:
        result = None
        check = CheckResult(False, f"Step crashed: {type(error).__name__}: {error}")

    log_event(run_id, step.name, attempt, check.ok, check.message)

    if check.ok:
        # Passed: keep the result and move to the next step.
        state.artifacts[step.name] = result
        state.step_index += 1
        state.attempts = 0
        if state.step_index >= len(steps):
            state.status = "done"
    elif attempt < step.max_attempts:
        # Failed, but we still have tries left. The next advance() tries again.
        state.attempts = attempt
    else:
        # Failed too many times: stop and ask a human. This is what stops loops.
        state.attempts = attempt
        state.status = "waiting_for_human"
        state.question = (
            f"Step '{step.name}' failed {attempt} times. "
            f"Last problem: {check.message}. "
            f"Fix the problem, then press Retry. Or press Cancel."
        )

    # 4. Write the state.
    save_state(state)
    return state


def run_until_stop(run_id: int, max_calls: int = 100) -> RunState:
    """Call advance() again and again until the run is not "running" anymore.
    max_calls is only a safety net."""
    state = load_state(run_id)
    for _ in range(max_calls):
        if state.status != "running":
            break
        state = advance(run_id)
    return state


def answer(run_id: int, action: str) -> RunState:
    """The human's answer to a question. Waiting for a human is just a status:
    the engine does nothing until this function is called."""
    state = load_state(run_id)
    if state.status != "waiting_for_human":
        raise ValueError("This run is not waiting for a human")
    if action == "retry":
        state.status = "running"
        state.attempts = 0  # the human fixed something, so we get 3 new tries
        state.question = None
    elif action == "cancel":
        state.status = "cancelled"
    else:
        raise ValueError(f"Unknown action: {action}")
    save_state(state)
    return state
