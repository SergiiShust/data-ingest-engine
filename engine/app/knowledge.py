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
It uses MERGE (create-or-update), so running it twice is safe.
"""

import os
from neo4j import GraphDatabase

NEO4J_URL = os.environ.get("NEO4J_URL", "bolt://neo4j:7687")


def _get_driver():
    # No auth: NEO4J_AUTH=none in docker-compose.yml.
    return GraphDatabase.driver(NEO4J_URL)


def write_to_neo4j(card: dict, profile: dict) -> dict:
    """Create/update nodes and edges for one table. Returns a summary."""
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
            "ON CREATE SET t.layer = 'raw', t.source = $source "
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
        edges_created += 1

        # 4. The silver table node.
        silver_table = f"silver.{table_name}"
        result = session.run(
            "MERGE (t:Table {name: $name}) "
            "ON CREATE SET t.layer = $layer, t.source = $source, "
            "  t.freshness = $freshness, t.description = $desc "
            "SET t.primary_key = $pk "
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
        edges_created += 1

        # 6. Silver DERIVES_FROM raw.
        result = session.run(
            "MATCH (s:Table {name: $silver}) "
            "MATCH (r:Table {name: $raw}) "
            "MERGE (s)-[:DERIVES_FROM]->(r) "
            "RETURN s, r",
            silver=silver_table,
            raw=raw_table,
        )
        edges_created += 1

        # 7. The entity node (simple: one entity per table).
        result = session.run(
            "MERGE (e:Entity {name: $name}) "
            "RETURN e",
            name=entity_name,
        )
        nodes_created += _count_created(result)

        # 8. Each column: a Column node, HAS_COLUMN edge, MAPS_TO entity edge.
        for col in card.get("columns", []):
            col_full = f"{silver_table}.{col['name']}"

            result = session.run(
                "MERGE (c:Column {name: $name}) "
                "ON CREATE SET c.type = $type, c.nullable = $nullable, "
                "  c.description = $desc "
                "SET c.entity_attribute = $attr "
                "RETURN c",
                name=col_full,
                type=col.get("type", "text"),
                nullable=col.get("nullable", True),
                desc=col.get("description", ""),
                attr=col.get("entity_attribute", ""),
            )
            nodes_created += _count_created(result)

            # Table HAS_COLUMN.
            session.run(
                "MATCH (t:Table {name: $table}) "
                "MATCH (c:Column {name: $col}) "
                "MERGE (t)-[:HAS_COLUMN]->(c) "
                "RETURN t, c",
                table=silver_table,
                col=col_full,
            )
            edges_created += 1

            # Column MAPS_TO entity.
            session.run(
                "MATCH (c:Column {name: $col}) "
                "MATCH (e:Entity {name: $entity}) "
                "MERGE (c)-[:MAPS_TO]->(e) "
                "RETURN c, e",
                col=col_full,
                entity=entity_name,
            )
            edges_created += 1

    driver.close()
    return {"nodes_created": nodes_created, "edges_created": edges_created}


def _count_created(result) -> int:
    """Count how many nodes were created (not just matched) by a MERGE."""
    summary = result.consume()
    return summary.counters.nodes_created


def _layer_description(layer: str) -> str:
    descriptions = {
        "raw": "Data exactly as it arrived, all text columns.",
        "silver": "Cleaned and typed data, built by dbt.",
        "gold": "Business-level aggregates and joins.",
        "diamond": "Curated, documented, ready for reporting.",
    }
    return descriptions.get(layer, "")
