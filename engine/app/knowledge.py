"""
Knowledge graph: write nodes and edges to Neo4j.

The graph has four kinds of nodes:
  - Entity:  a business concept (Customer, Vehicle, RepairOrder)
  - Table:   a data table (raw.customers, silver.customers)
  - Column:  a column in a table (customer_id, email)
  - Layer:   a medallion layer (raw, silver, gold, diamond)

And six kinds of edges:
  - IN_LAYER:      table belongs to a layer
  - HAS_COLUMN:    table has a column
  - MAPS_TO:       column represents an entity attribute
  - DERIVES_FROM:  silver table comes from raw table
  - SAME_AS:       same data in a different table
  - REFERENCES:    foreign key or business link

The build_knowledge step calls write_to_neo4j() once per table.
It uses MERGE (find it, or create it) and then SET (write the newest values),
so running it twice is safe and the graph always shows the last run.

The step's check calls find_graph_problems(), which reads the graph back.
"""

import os
from neo4j import GraphDatabase

NEO4J_URL = os.environ.get("NEO4J_URL", "bolt://neo4j:7687")


def _get_driver():
    # No auth: NEO4J_AUTH=none in docker-compose.yml.
    return GraphDatabase.driver(NEO4J_URL)


def write_to_neo4j(card: dict, profile: dict) -> dict:
    """Create/update nodes and edges for one table.

    Returns how many nodes and edges are NEW. On a second run of the same table
    both numbers can be 0. That is fine: everything was already there.
    """
    driver = _get_driver()
    nodes_created = 0
    edges_created = 0

    table_name = card["table"]
    layer = card.get("layer", "silver")
    source_file = card.get("source", "")
    entity_name = card.get("entity", table_name)

    with driver.session() as session:
        # 1. Make sure the layer node exists.
        result = session.run(
            "MERGE (l:Layer {name: $name}) "
            "ON CREATE SET l.description = $desc "
            "RETURN l",
            name=layer,
            desc=_layer_description(layer),
        )
        nodes_created += _count_created(result)

        # 2. The raw table node.
        raw_table = f"raw.{table_name}"
        result = session.run(
            "MERGE (t:Table {name: $name}) "
            "SET t.layer = 'raw', t.source = $source "
            "RETURN t",
            name=raw_table,
            source=source_file,
        )
        nodes_created += _count_created(result)

        # 3. The raw table is IN_LAYER raw.
        result = session.run(
            "MERGE (l:Layer {name: 'raw'}) "
            "ON CREATE SET l.description = 'Data exactly as it arrived, all text columns.' "
            "RETURN l",
        )
        nodes_created += _count_created(result)

        result = session.run(
            "MATCH (t:Table {name: $table}) "
            "MATCH (l:Layer {name: 'raw'}) "
            "MERGE (t)-[:IN_LAYER]->(l) "
            "RETURN t, l",
            table=raw_table,
        )
        edges_created += _count_edges_created(result)

        # 4. The silver table node.
        silver_table = f"silver.{table_name}"
        result = session.run(
            "MERGE (t:Table {name: $name}) "
            "SET t.layer = $layer, t.source = $source, "
            "  t.freshness = $freshness, t.description = $desc, "
            "  t.primary_key = $pk "
            "RETURN t",
            name=silver_table,
            layer=layer,
            source=source_file,
            freshness=card.get("freshness", ""),
            desc=card.get("description", ""),
            pk=card.get("primary_key", ""),
        )
        nodes_created += _count_created(result)

        # 5. Silver table IN_LAYER.
        result = session.run(
            "MATCH (t:Table {name: $table}) "
            "MATCH (l:Layer {name: $layer}) "
            "MERGE (t)-[:IN_LAYER]->(l) "
            "RETURN t, l",
            table=silver_table,
            layer=layer,
        )
        edges_created += _count_edges_created(result)

        # 6. Silver DERIVES_FROM raw.
        result = session.run(
            "MATCH (s:Table {name: $silver}) "
            "MATCH (r:Table {name: $raw}) "
            "MERGE (s)-[:DERIVES_FROM]->(r) "
            "RETURN s, r",
            silver=silver_table,
            raw=raw_table,
        )
        edges_created += _count_edges_created(result)

        # 7. The entity node (simple: one entity per table).
        result = session.run(
            "MERGE (e:Entity {name: $name}) "
            "RETURN e",
            name=entity_name,
        )
        nodes_created += _count_created(result)

        # 8. Remove columns that are in the graph from an earlier run,
        #    but are not in the table anymore. DETACH also removes their edges.
        session.run(
            "MATCH (t:Table {name: $table})-[:HAS_COLUMN]->(c:Column) "
            "WHERE NOT c.name IN $names "
            "DETACH DELETE c",
            table=silver_table,
            names=[f"{silver_table}.{col['name']}" for col in card.get("columns", [])],
        ).consume()

        # 9. Each column: a Column node, HAS_COLUMN edge, MAPS_TO entity edge.
        for col in card.get("columns", []):
            col_full = f"{silver_table}.{col['name']}"

            result = session.run(
                "MERGE (c:Column {name: $name}) "
                "SET c.type = $type, c.nullable = $nullable, "
                "  c.description = $desc, c.entity_attribute = $attr "
                "RETURN c",
                name=col_full,
                type=col.get("type", "text"),
                nullable=col.get("nullable", True),
                desc=col.get("description", ""),
                attr=col.get("entity_attribute", ""),
            )
            nodes_created += _count_created(result)

            # Table HAS_COLUMN.
            result = session.run(
                "MATCH (t:Table {name: $table}) "
                "MATCH (c:Column {name: $col}) "
                "MERGE (t)-[:HAS_COLUMN]->(c) "
                "RETURN t, c",
                table=silver_table,
                col=col_full,
            )
            edges_created += _count_edges_created(result)

            # Column MAPS_TO entity.
            result = session.run(
                "MATCH (c:Column {name: $col}) "
                "MATCH (e:Entity {name: $entity}) "
                "MERGE (c)-[:MAPS_TO]->(e) "
                "RETURN c, e",
                col=col_full,
                entity=entity_name,
            )
            edges_created += _count_edges_created(result)

    driver.close()
    return {"nodes_created": nodes_created, "edges_created": edges_created}


def find_graph_problems(card: dict) -> list[str]:
    """Read the table back from Neo4j and compare it with the info card.
    Returns a list of problems. An empty list means the graph is right."""
    silver_table = f"silver.{card['table']}"
    problems = []

    with _get_driver() as driver, driver.session() as session:
        # The table node, with its two edges: to its layer and to the raw table.
        record = session.run(
            "MATCH (t:Table {name: $silver}) "
            "RETURN EXISTS { (t)-[:IN_LAYER]->(:Layer {name: $layer}) } AS in_layer, "
            "       EXISTS { (t)-[:DERIVES_FROM]->(:Table {name: $raw}) } AS from_raw",
            silver=silver_table,
            layer=card["layer"],
            raw=f"raw.{card['table']}",
        ).single()
        if record is None:
            return [f"{silver_table} is not in the graph"]
        if not record["in_layer"]:
            problems.append(f"{silver_table} has no IN_LAYER edge to {card['layer']}")
        if not record["from_raw"]:
            problems.append(f"{silver_table} has no DERIVES_FROM edge to the raw table")

        # The columns that are linked to the table AND to the entity, with their types.
        rows = session.run(
            "MATCH (:Table {name: $silver})-[:HAS_COLUMN]->(c:Column) "
            "RETURN c.name AS name, c.type AS type, "
            "       EXISTS { (c)-[:MAPS_TO]->(:Entity {name: $entity}) } AS mapped",
            silver=silver_table,
            entity=card["entity"],
        )
        found = {row["name"]: (row["type"], row["mapped"]) for row in rows}

    expected = {f"{silver_table}.{c['name']}": (c["type"], True) for c in card["columns"]}
    for name in sorted(expected.keys() | found.keys()):
        if name not in found:
            problems.append(f"{name} is missing")
        elif name not in expected:
            problems.append(f"{name} is in the graph, but not in the table")
        elif found[name] != expected[name]:
            problems.append(f"{name} has the wrong type or no MAPS_TO edge")
    return problems


def _count_created(result) -> int:
    """Count how many nodes were created (not just matched) by a MERGE."""
    summary = result.consume()
    return summary.counters.nodes_created


def _count_edges_created(result) -> int:
    """The same, for edges."""
    return result.consume().counters.relationships_created


def _layer_description(layer: str) -> str:
    descriptions = {
        "raw": "Data exactly as it arrived, all text columns.",
        "silver": "Cleaned and typed data, built by dbt.",
        "gold": "Business-level aggregates and joins.",
        "diamond": "Curated, documented, ready for reporting.",
    }
    return descriptions.get(layer, "")
