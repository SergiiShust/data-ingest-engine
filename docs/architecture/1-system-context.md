# 1. System context: one local system; only the AI model is outside

- **Diagram type:** C4 level 1, system context diagram.
- **Scope:** the Data Ingest Engine software system, the person who uses it, and the systems it depends on.
- **Next level:** [2-containers.md](2-containers.md). Back to the [index](README.md).

```mermaid
---
title: "System context: Data Ingest Engine (C4 level 1)"
---
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
  P(["<b>Data engineer</b><br/><i>[Person]</i><br/>Puts CSV files in landing/,<br/>starts runs, approves or<br/>comments on contracts,<br/>merges branches."])
  S("<b>Data Ingest Engine</b><br/><i>[Software system]</i><br/>State machine that turns a CSV file<br/>into a raw Postgres table, an approved<br/>data contract, dbt code and a typed<br/>silver table. Code checks<br/>each step; after 3 failed tries it asks you.<br/>Airflow rebuilds merged tables daily.")
  A("<b>Anthropic API</b><br/><i>[Software system, external]</i><br/>Hosts the Claude model<br/>(claude-sonnet-5-5) that writes<br/>the contract and the dbt code.")

  P -- "Uses the web UI;<br/>drops CSV files; uses Airflow UI<br/><i>[HTTP :5173, :8080, file copy]</i>" --> S
  S -- "Asks Claude to write<br/>contract and dbt code<br/><i>[HTTPS, via OpenCode]</i>" --> A

  classDef person fill:#ffffff,stroke:#0b4f8a,stroke-width:3px,color:#10131a
  classDef system fill:#ffffff,stroke:#0b4f8a,stroke-width:3px,color:#10131a
  classDef ext fill:#eceef0,stroke:#6b7078,stroke-width:2px,color:#10131a
  class P person
  class S system
  class A ext
  linkStyle 1 stroke:#c0392b,stroke-width:2.5px
```

The data engineer works only with the system (the engine's web page, Airflow, and the folders). The engine needs one outside system: the Anthropic API,
which hosts the Claude model. That is the only call that leaves your machine (red arrow).

## Key

| What you see | Meaning |
|--------------|---------|
| Stadium shape, thick dark blue outline | Person |
| Rounded box, thick dark blue outline | The software system we build |
| Rounded box, grey fill | External system (not ours) |
| Solid line, one arrowhead | Call or dependency, from the element that starts it to the element it uses |
| Red line | Data leaves your machine over the internet |
| *[brackets]* | Technology, protocol or port |

Full notation and acronyms: [README.md](README.md#notation-the-same-in-all-diagrams).

## Elements

| Name | Type | Technology | Description | Reference |
|------|------|------------|-------------|-----------|
| Data engineer | Person | – | Puts CSV files in `landing/`, starts runs, approves or comments on contracts, merges a run's branch in `generated-repo/`, watches Airflow | [HOW-IT-WORKS.md §7](../HOW-IT-WORKS.md#7-the-web-page) |
| Data Ingest Engine | Software system | Docker Compose: two Postgres databases (engine state, warehouse), Python, Node, OpenCode, Airflow | State machine: CSV → raw table → contract → dbt code → silver table → git. Code checks every step; 3 failed tries, then it asks a human. Airflow rebuilds the merged tables every day | [docker-compose.yml](../../docker-compose.yml) |
| Anthropic API | Software system, external | HTTPS API, model `claude-sonnet-5-5` | Hosts Claude, which writes the contract and the dbt code | [opencode.json](../../opencode/opencode.json), [Claude API](https://platform.claude.com/docs/en/api/overview) |

## Arrows

| From | To | What it means | Technology / protocol |
|------|----|---------------|-----------------------|
| Data engineer | Data Ingest Engine | Uses the web UI and the Airflow UI; drops CSV files into `landing/` | HTTP :5173 and :8080, file copy |
| Data Ingest Engine | Anthropic API | Asks Claude to write the contract and the dbt code | HTTPS, only from the OpenCode container |

## References

- C4 system context diagram: <https://c4model.com/diagrams/system-context>
- Design rule "the engine never calls the model directly; only OpenCode does": [CLAUDE.md](../../CLAUDE.md)
- Credentials (`ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in `.env`): [HOW-IT-WORKS.md §2](../HOW-IT-WORKS.md#2-the-parts-docker-services)
