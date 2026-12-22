# Architecture: C4 diagrams

These files show how the Data Ingest Engine works **today** (phase 2 done).
They use the [C4 model](https://c4model.com): each level zooms into one box of the level above.

| # | File | C4 level | Scope |
|---|------|----------|-------|
| 1 | [1-system-context.md](1-system-context.md) | 1, system context | The system, its user, and the outside systems |
| 2 | [2-containers.md](2-containers.md) | 2, containers | Inside the system: Docker services, the browser app, and the folders |
| 3 | [3-engine-components.md](3-engine-components.md) | 3, components | Inside the Engine API container: the Python modules |
| – | [why-opencode.md](why-opencode.md) | (not a diagram) | Why we use OpenCode, and where it beats the Claude Agent SDK |

The diagrams are written in [Mermaid](https://mermaid.js.org/syntax/flowchart.html).
GitHub and most editors (VS Code with a Mermaid extension) draw them.
Every diagram also has a table of its elements and a table of its arrows, so you can read it even
where Mermaid is not drawn.

Not shown, because it is not built yet (phase 3): `dbt build` into a `silver` schema,
publishing the code to a git repository, and Airflow. See [PLAN.md](../PLAN.md).

---

## Notation (the same in all diagrams)

Each diagram has its own key with only what it uses. This is the full list.

| What you see | Meaning |
|--------------|---------|
| Stadium shape (round ends), thick dark blue outline | A person |
| Rounded box, thick dark blue outline | The software system we build |
| Rounded box, blue outline | A container: something that runs or holds data |
| Rounded box, light blue outline | A component: a module inside a container |
| Rounded box, grey fill, grey outline | Outside our system (external system) |
| Box with square corners | An app that runs in your web browser |
| Cylinder | A database |
| Box with double lines on the sides | A folder on disk (a file store) |
| Dashed border with a name at the top | Boundary: everything inside belongs to the named system or container |
| Solid line, one arrowhead | A call or a dependency. It points **from** the element that starts it **to** the element it uses |
| Red line | Data leaves your machine over the internet |
| Arrow text | The plain text is the intent. The text in *[brackets]* is the technology, protocol or port |
| Box text | **Name**, then *[type: technology]*, then a short description |
| Box size, icons | Size has no meaning. No icons are used |

Colours are light on purpose, so the diagrams print well.

## Glossary

| Word | Meaning |
|------|---------|
| API | Application programming interface |
| SPA | Single-page application: one web page that changes itself with JavaScript |
| HTTP / HTTPS | The web protocol / the same, encrypted |
| JSON | JavaScript Object Notation, the text format of the API calls |
| SQL | Structured Query Language, how the engine talks to Postgres |
| COPY | The Postgres command that bulk-loads CSV rows |
| CSV | Comma-separated values file |
| CLI | Command-line interface (a program you run as a command) |
| dbt | data build tool: turns SQL `select` files into tables and tests them |
| I/O | Input/output: reading and writing files |
| TCP | The network protocol that Postgres connections use |
| :5173 etc. | Port numbers. 5173 web UI, 8000 engine, 4096 OpenCode (inside Docker only), 5432 Postgres inside Docker (5433 from your Mac) |
| psycopg 3 | The Python library for Postgres |
| httpx | The Python library for HTTP calls |
| FastAPI, Vite | A Python web framework; a JavaScript dev server and build tool |
| LSP | Language Server Protocol: a tool that finds errors in code while you write |
| MCP | Model Context Protocol: a standard way to give an agent extra tools |

---

## References

### In this repo

- [HOW-IT-WORKS.md](../HOW-IT-WORKS.md): how the code works, step by step
- [PLAN.md](../PLAN.md): decisions, phases and open questions
- [docker-compose.yml](../../docker-compose.yml): the 4 services, ports and mounted folders
- [opencode/opencode.json](../../opencode/opencode.json): the model and the agent's permissions
- [opencode/Dockerfile](../../opencode/Dockerfile): the OpenCode image (version pinned)
- [engine/Dockerfile](../../engine/Dockerfile), [engine/requirements.txt](../../engine/requirements.txt): the engine image and its libraries
- [engine/app/](../../engine/app/): the engine's Python modules
- [web/vite.config.js](../../web/vite.config.js): the `/api` proxy to the engine
- [web/src/App.jsx](../../web/src/App.jsx), [web/src/api.js](../../web/src/api.js): the web page

### C4 and diagrams

- C4 model: <https://c4model.com>
- System context diagram: <https://c4model.com/diagrams/system-context>
- Container diagram: <https://c4model.com/diagrams/container>
- Component diagram: <https://c4model.com/diagrams/component>
- Diagram review checklist (these diagrams follow it): <https://c4model.com/diagrams/checklist>
- Mermaid flowchart syntax: <https://mermaid.js.org/syntax/flowchart.html>

### Tools used by the system

- OpenCode (source): <https://github.com/sst/opencode>
- OpenCode server and HTTP API: <https://opencode.ai/docs/server/>
- OpenCode config, agents, permissions: <https://opencode.ai/docs/config/>, <https://opencode.ai/docs/agents/>, <https://opencode.ai/docs/permissions/>
- OpenCode models and providers: <https://opencode.ai/docs/models/>, <https://opencode.ai/docs/providers/>
- OpenCode language servers and formatters: <https://opencode.ai/docs/lsp/>, <https://opencode.ai/docs/formatters/>
- Claude Agent SDK: <https://code.claude.com/docs/en/agent-sdk/overview>
- Claude API (Anthropic): <https://platform.claude.com/docs/en/api/overview>
- dbt `parse` command: <https://docs.getdbt.com/reference/commands/parse>
- PostgreSQL 16 `COPY`: <https://www.postgresql.org/docs/16/sql-copy.html>
- PostgreSQL 16 `pg_input_is_valid` (used by the contract check): <https://www.postgresql.org/docs/16/functions-info.html>
- FastAPI: <https://fastapi.tiangolo.com/>
- Vite server proxy: <https://vite.dev/config/server-options>
- psycopg 3: <https://www.psycopg.org/psycopg3/docs/>
- httpx: <https://www.python-httpx.org/>
