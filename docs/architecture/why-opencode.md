# Why OpenCode, and not the Claude Agent SDK or a plain API call?

Back to the [index](README.md). Where OpenCode sits: [2-containers.md](2-containers.md).

**Short answer:** OpenCode is the agent runtime for the two model steps. Today it is more than we
strictly need, but it keeps the AI part isolated and gets us ready for phase 3. Switching is the
user's call, because "only OpenCode calls the model" is a design rule in [CLAUDE.md](../../CLAUDE.md).

## What OpenCode does today

Only the model steps `write_contract` and `generate_code` use it. For each one the engine:

1. Opens a new OpenCode session in `output/<table>/`.
2. Sends one task in plain words, for example "write contract.yml from this profile".
3. Waits. OpenCode talks to Claude; Claude uses tools to read and write files in that folder.
4. Reads the files when it is done. A code check decides if they are good.

See [engine/app/opencode.py](../../engine/app/opencode.py) and [engine/app/steps.py](../../engine/app/steps.py).

So OpenCode gives us an **agent runtime** (an "agent harness"):

- **The tool loop:** Claude asks to read or write a file, OpenCode does it, sends back the result,
  and repeats until Claude is done.
- **Permissions** in [opencode.json](../../opencode/opencode.json): the agent may edit files, but may
  not run shell commands, use the web, or leave its folder.
- **Isolation:** it runs in its own container. Only that container holds the Anthropic credential.
  The engine has no key and never calls the model.

## Why we picked it

- The first plan said some steps would "use the OpenCode agent". Learning to drive a coding agent
  from a state machine is part of this PoC.
- It is open source and works with many model providers. That mattered while Microsoft Foundry
  was still an option.
- `opencode serve` has an HTTP API, so it fits as one more Docker service.

## Do we need it right now? Honestly, not really

Today's tasks are small and one-shot: write one YAML file, then one SQL file and one schema file.
A **plain Claude API call** would also work: send the profile, get the YAML back as text, and the
engine writes the file. That has fewer moving parts and is faster. But then the engine would call
the model itself, which breaks the design rule.

An agent pays off when a step must look around and repeat: read several files, run `dbt build`,
see an error, fix it. That kind of work comes in phase 3.

## The three options

| | OpenCode (today) | Claude Agent SDK | Plain Claude API |
|---|---|---|---|
| What it is | Separate agent server, called over HTTP | Python library with the same kind of agent loop and built-in file tools | One request in, one reply out |
| Agent loop and tools | Yes | Yes | No. Any loop is ours to write |
| Permissions | `opencode.json` | Set in code (allowed tools, working folder) | Not needed |
| Where it runs | Its own container | Inside the engine, or in its own small service | Inside the engine |
| Model providers | Many | Claude only | Claude only |
| Extra parts | 1 container, pinned version, its own API | 1 library | None |
| Keeps "engine never calls the model" | Yes | Only in its own container | No |

## Recommendation

- **For learning and for phase 3:** keep an agent. OpenCode works today and is tested, so there is
  no strong reason to switch now.
- **If we only ever use Claude** (Foundry is dropped): the **Claude Agent SDK** is the more natural
  choice. It is the same kind of agent, maintained by Anthropic, with no third-party server. It keeps
  the key isolated only if it runs in its own small container, as OpenCode does now.
- **If we want the simplest thing:** plain API calls are enough for today's two steps, but we lose
  the agent part and must change the design rule.

**Next step:** keep OpenCode until phase 3. Then compare the options on a real multi-step task:
`dbt build` fails and the agent fixes it.

---

## Where OpenCode can beat the Claude Agent SDK in our engine

Today we use only 2 OpenCode endpoints (create a session, send a message), so today it does not
beat the Agent SDK. Its edge comes from using more of it. The main reason: OpenCode is a
**separate server that keeps its sessions**; the Agent SDK is a **library inside our Python process**.
Our rule is "nothing in Python memory between calls", and a server fits that rule better.

Every endpoint below was checked on our running OpenCode 1.19.6 (its API page is at
`http://opencode:4096/doc`, inside Docker).

| Use case | What OpenCode gives | How it helps the ingestion engine | With the Agent SDK |
|---|---|---|---|
| 1. Live progress in the web UI | Event stream `GET /session/{id}/event`; agent to-do list `GET /session/{id}/todo` | A model step is no longer a 1–2 minute black box: the page shows "reads profile → writes contract.yml → done" | Messages stream inside the engine process; we build our own way to send them to the browser |
| 2. See what the agent did | Sessions are kept: every message and tool call `GET /session/{id}/message`; file diff per message `GET /session/{id}/diff` | Save `session_id` in `artifacts`. When a step fails 3 times, the page shows what the agent did on each try | We save the transcript ourselves |
| 3. Clean undo on a failed check | `POST /session/{id}/revert` puts files back as before the change | Replaces the hand-written "delete old files" in `steps.py`; matters more in phase 3, when the agent edits more files | Possible, but more work in our code |
| 4. Steps that do not block the engine | `POST /session/{id}/prompt_async`, `/abort`, `GET /session/status` | Today `advance()` waits up to 10 min in one HTTP call, and a restart loses the try. Instead: start the agent, save `session_id` in Postgres, check later. Work goes on even if the engine restarts | Not possible: the agent lives inside our process |
| 5. Human answer in the middle of a step (phase 3) | Permission "ask"; pending requests `GET /permission`; answer `POST /permission/{id}/reply` | "Agent wants to run `dbt build --full-refresh`" becomes `waiting_for_human` in the web page; the agent waits inside OpenCode. Caveat: part of the state then lives in OpenCode, which bends our rule and needs a decision | The permission callback runs in our process, so the engine must stay alive and wait |
| 6. Many providers, local models (strongest point) | Model per agent in `opencode.json`; per session `POST /api/session/{id}/model` | **Sensitive CSVs:** a local model (for example through Ollama) keeps sample values on your machine. **Cost:** a cheap model for `write_contract`, a stronger one for `generate_code`. **Testing:** run a step with two models and compare check pass rates | Claude only (from Anthropic or through cloud partners) |
| 7. Agents set up in files | Named agents in `opencode.json` or markdown, each with its own prompt, model and permissions | `contract-writer` and `dbt-coder`; for example "dbt-coder may run only `dbt *`". Change behaviour without a Python change | Much of this is possible too, but mostly in code |
| 8. Checks while the agent writes | Language servers (LSP) and formatters run after each edit; errors go back to the model | YAML schema check for `contract.yml`, `sqlfluff` for dbt SQL, so fewer tries fail our code checks. Not set up yet: `/lsp` and `/formatter` are empty in our image | We write it ourselves as a hook |

### Same in both (not a reason to choose)

Database access through MCP (the agent could query `raw.<table>` to check types itself), skills,
subagents, and limits on tools and folders.

### Where the Agent SDK wins

- **Plain Python inside the engine:** no HTTP hop, no extra container. We were already hit by
  OpenCode's API changing (`/session/{id}/message` vs `/api/session/{id}/prompt`, see [PLAN.md](../PLAN.md)).
- **Made by Anthropic for Claude:** the same harness as Claude Code.
- **Hooks in Python,** next to our checks in `steps.py`. **Fewer parts** to run.

### Verdict

OpenCode wins clearly on #6 (many providers and local models) and #1–#5 (a server that keeps
sessions, which fits our stateless engine). The SDK wins on simplicity. If we keep using only
today's 2 endpoints, the SDK would be the simpler choice. The cheapest real win from OpenCode is
#1 and #2 (live progress and the agent's actions in the web page), which need no change to the
design rules.

## References

- OpenCode source: <https://github.com/sst/opencode>
- OpenCode server and HTTP API (sessions, events, revert, permissions): <https://opencode.ai/docs/server/>
- OpenCode agents (named agents with their own prompt, model and permissions): <https://opencode.ai/docs/agents/>
- OpenCode permissions (`allow`, `ask`, `deny`): <https://opencode.ai/docs/permissions/>
- OpenCode models and providers (local models included): <https://opencode.ai/docs/models/>, <https://opencode.ai/docs/providers/>
- OpenCode language servers and formatters: <https://opencode.ai/docs/lsp/>, <https://opencode.ai/docs/formatters/>
- Claude Agent SDK: <https://code.claude.com/docs/en/agent-sdk/overview>
- Claude API: <https://platform.claude.com/docs/en/api/overview>
- Our OpenCode client: [engine/app/opencode.py](../../engine/app/opencode.py); our OpenCode config: [opencode/opencode.json](../../opencode/opencode.json)
