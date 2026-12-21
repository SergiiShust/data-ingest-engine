"""
A tiny client for the OpenCode server (the AI coding agent).

The engine never calls the model itself. It gives OpenCode a task in plain
words, and OpenCode (with Claude) writes files in a folder. Then a normal
code check in steps.py looks at those files.

Which model is used, and what the agent may do (edit files: yes, run shell
commands: no), is set in ONE file: opencode/opencode.json.

How one task works (2 HTTP calls):
  1. POST /session?directory=<folder>      -> a new, empty conversation in that folder
  2. POST /session/<id>/message            -> send the task; the call returns
                                              when the agent has finished
"""

import os
from pathlib import Path

import httpx

OPENCODE_URL = os.environ.get("OPENCODE_URL", "http://opencode:4096")

# The agent may need a few minutes to write files. Wait up to 10 minutes.
TIMEOUT_SECONDS = 600


def ask_agent(folder: Path, task: str, title: str) -> str:
    """Give OpenCode one task to do in one folder. Wait until it is done.
    Return the agent's last text answer. Raise an error if something went wrong
    (the engine then counts it as a failed try)."""
    folder.mkdir(parents=True, exist_ok=True)
    # "directory" tells OpenCode which folder to work in.
    params = {"directory": str(folder)}

    with httpx.Client(base_url=OPENCODE_URL, timeout=TIMEOUT_SECONDS) as client:
        # 1. A new session for every task: the agent sees only this step's input.
        response = client.post("/session", params=params, json={"title": title})
        response.raise_for_status()
        session_id = response.json()["id"]

        # 2. Send the task and wait for the answer.
        response = client.post(
            f"/session/{session_id}/message",
            params=params,
            json={"parts": [{"type": "text", "text": task}]},
        )
        response.raise_for_status()
        reply = response.json()

    # A model error (for example a wrong API key) comes back inside the reply.
    error = reply["info"].get("error")
    if error:
        message = error.get("data", {}).get("message") or error.get("name")
        raise RuntimeError(f"OpenCode error: {message}")

    texts = [part["text"] for part in reply.get("parts", []) if part.get("type") == "text"]
    return "\n".join(texts).strip()
