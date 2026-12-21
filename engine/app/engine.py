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

A human step (who="human") is different: advance() does not run anything.
It only sets the status to "waiting_for_human". The human's answer
(approve, or a comment) moves the run on, in answer().
"""

from .state import RunState, load_state, log_event, save_state
from .steps import CheckResult
from .workflows import get_steps, step_index


def advance(run_id: int) -> RunState:
    # 1. Read the state.
    state = load_state(run_id)
    if state.status != "running":
        return state  # done, cancelled, or waiting for a human: nothing to do

    steps = get_steps(state.workflow)
    step = steps[state.step_index]
    attempt = state.attempts + 1

    # A human step: nothing to run. Stop and wait for the human's answer.
    if step.who == "human":
        state.status = "waiting_for_human"
        state.question = step.question
        save_state(state)
        return state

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
        go_to_next_step(state, len(steps))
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


def go_to_next_step(state: RunState, step_count: int) -> None:
    """Move to the next step. After the last step, the run is done."""
    state.step_index += 1
    state.attempts = 0
    if state.step_index >= step_count:
        state.status = "done"


def run_until_stop(run_id: int, max_calls: int = 100) -> RunState:
    """Call advance() again and again until the run is not "running" anymore.
    max_calls is only a safety net."""
    state = load_state(run_id)
    for _ in range(max_calls):
        if state.status != "running":
            break
        state = advance(run_id)
    return state


def answer(run_id: int, action: str, comment: str | None = None) -> RunState:
    """The human's answer to a question. Waiting for a human is just a status:
    the engine does nothing until this function is called.

    Actions:
      retry    a step failed 3 times; the human fixed the problem, try again
      cancel   stop the run for good
      approve  (human step only) the human says yes: go to the next step
      comment  (human step only) the human asks for a change: go back to the
               step in back_to. That step reads all comments and makes a new
               version. Then the human reviews again. (Like a chat.)
    """
    state = load_state(run_id)
    if state.status != "waiting_for_human":
        raise ValueError("This run is not waiting for a human")
    steps = get_steps(state.workflow)
    step = steps[state.step_index]

    if action == "cancel":
        state.status = "cancelled"
        save_state(state)
        return state

    if action == "retry":
        state.attempts = 0  # the human fixed something, so we get 3 new tries
    elif action in ("approve", "comment"):
        if step.who != "human":
            raise ValueError(f"Step '{step.name}' is not a human step")
        # The human step's result: approved or not, and ALL comments so far.
        review = state.artifacts.get(step.name) or {"approved": False, "comments": []}
        if action == "approve":
            review["approved"] = True
            state.artifacts[step.name] = review
            log_event(run_id, step.name, 1, True, "Approved by a human")
            go_to_next_step(state, len(steps))
        else:
            if not comment or not comment.strip():
                raise ValueError("The comment is empty")
            review["comments"].append(comment.strip())
            state.artifacts[step.name] = review
            # "ok" is False only because the step is not finished yet.
            log_event(run_id, step.name, 1, False, f"Comment: {comment.strip()}")
            # Go back. The earlier step reads the comments from the artifacts.
            state.step_index = step_index(state.workflow, step.back_to)
            state.attempts = 0
    else:
        raise ValueError(f"Unknown action: {action}")

    if state.status == "waiting_for_human":  # not "done" after the last step
        state.status = "running"
    state.question = None
    save_state(state)
    return state
