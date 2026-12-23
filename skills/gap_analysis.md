# Skill: Gap Analysis

## What it does

Compares a list of expected tables (or entities) against what actually exists
in the knowledge graph. Reports what is there and what is missing.

## Inputs

- `expected`: a list of table names or entity names that should exist.
- `layer` (optional): which medallion layer to check (default: `silver`).

## Logic

1. For each expected item, search the knowledge graph for a matching node.
2. If the node exists, mark it as "found" and note its layer, freshness, and source.
3. If the node does not exist, mark it as "gap".
4. Return a report: found items, missing items, and a summary.

## Example

Input:
```yaml
expected:
  - customers
  - orders
  - vehicles
  - appointments
layer: silver
```

Output:
```yaml
found:
  - table: silver.customers
    source: landing/customers.csv
    freshness: on-demand
  - table: silver.orders
    source: landing/orders.csv
    freshness: on-demand
gaps:
  - name: vehicles
    note: No table found in silver layer.
  - name: appointments
    note: No table found in silver layer.
summary: "2 of 4 tables exist in silver. 2 gaps."
```
