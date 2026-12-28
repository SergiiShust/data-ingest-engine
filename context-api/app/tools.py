"""
The four tools of the Context API.

Each tool is a plain Python function. The FastAPI endpoints and the MCP
server both call the same functions. No duplication.

  - search_catalog(query)      vector search in Qdrant
  - get_lineage(table)         graph traversal in Neo4j
  - ask_about_table(table)     full info: card + graph + entity mapping
  - run_skill(name, params)    read a skill .md file and execute it
"""

import os
from pathlib import Path

from neo4j import GraphDatabase
from qdrant_client import QdrantClient
from fastembed import TextEmbedding

NEO4J_URL = os.environ.get("NEO4J_URL", "bolt://neo4j:7687")
QDRANT_URL = os.environ.get("QDRANT_URL", "http://qdrant:6333")
SKILLS_DIR = Path(os.environ.get("SKILLS_DIR", "/skills"))
COLLECTION = "data_catalog"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

_embedder = None


def _get_embedder() -> TextEmbedding:
    global _embedder
    if _embedder is None:
        _embedder = TextEmbedding(model_name=EMBEDDING_MODEL)
    return _embedder


def _embed(text: str) -> list[float]:
    """Embed one text string. Returns a vector."""
    embedder = _get_embedder()
    return list(embedder.embed([text]))[0].tolist()


# ---------------------------------------------------------------------------
# 1. search_catalog: vector search over info cards
# ---------------------------------------------------------------------------

def search_catalog(query: str, limit: int = 5) -> dict:
    """Find the most relevant tables and columns for a natural language query."""
    client = QdrantClient(url=QDRANT_URL)
    query_vec = _embed(query)

    try:
        results = client.query_points(
            collection_name=COLLECTION,
            query=query_vec,
            limit=limit,
        )
    except Exception as e:
        return {"query": query, "results": [], "error": str(e)}
    finally:
        client.close()

    hits = []
    for point in results.points:
        hits.append({
            "score": point.score,
            "kind": point.payload.get("kind"),
            "table": point.payload.get("table"),
            "column": point.payload.get("column"),
            "description": point.payload.get("description"),
            "text": point.payload.get("text"),
        })

    return {"query": query, "results": hits}


# ---------------------------------------------------------------------------
# 2. get_lineage: graph traversal in Neo4j
# ---------------------------------------------------------------------------

def get_lineage(table: str) -> dict:
    """Follow DERIVES_FROM edges to find where a table comes from."""
    driver = GraphDatabase.driver(NEO4J_URL)
    chain = []

    with driver.session() as session:
        # Find the table (try with and without schema prefix).
        result = session.run(
            "MATCH (t:Table) "
            "WHERE t.name = $name OR t.name ENDS WITH $dot_name "
            "OPTIONAL MATCH path = (t)-[:DERIVES_FROM*0..10]->(source:Table) "
            "RETURN nodes(path) AS chain "
            "ORDER BY length(path) DESC "
            "LIMIT 1",
            name=table,
            dot_name=f".{table}",
        )
        record = result.single()
        if record and record["chain"]:
            for node in record["chain"]:
                chain.append({
                    "name": node["name"],
                    "layer": node.get("layer", ""),
                    "source": node.get("source", ""),
                })

    driver.close()

    if not chain:
        # Try to find the table node at least.
        driver = GraphDatabase.driver(NEO4J_URL)
        with driver.session() as session:
            result = session.run(
                "MATCH (t:Table) "
                "WHERE t.name = $name OR t.name ENDS WITH $dot_name "
                "RETURN t",
                name=table,
                dot_name=f".{table}",
            )
            record = result.single()
            if record:
                node = record["t"]
                chain = [{"name": node["name"], "layer": node.get("layer", ""), "source": node.get("source", "")}]
        driver.close()

    return {"table": table, "lineage": chain}


# ---------------------------------------------------------------------------
# 3. ask_about_table: full info card + graph neighborhood
# ---------------------------------------------------------------------------

def ask_about_table(table: str) -> dict:
    """Everything we know about a table: columns, entity mapping, lineage."""
    driver = GraphDatabase.driver(NEO4J_URL)

    info = {"table": table, "found": False, "properties": {}, "columns": [], "lineage": [], "entity": None}

    with driver.session() as session:
        # The table node. Prefer silver (it has columns and entity mapping).
        result = session.run(
            "MATCH (t:Table) "
            "WHERE t.name = $name OR t.name ENDS WITH $dot_name "
            "RETURN t "
            "ORDER BY CASE WHEN t.layer = 'silver' THEN 0 "
            "              WHEN t.layer = 'gold' THEN 1 "
            "              WHEN t.layer = 'diamond' THEN 2 "
            "              ELSE 3 END "
            "LIMIT 1",
            name=table,
            dot_name=f".{table}",
        )
        record = result.single()
        if not record:
            driver.close()
            return info

        node = record["t"]
        info["found"] = True
        info["properties"] = dict(node)

        full_name = node["name"]

        # Columns.
        result = session.run(
            "MATCH (t:Table {name: $name})-[:HAS_COLUMN]->(c:Column) "
            "RETURN c",
            name=full_name,
        )
        for record in result:
            col = record["c"]
            info["columns"].append(dict(col))

        # Entity mapping.
        result = session.run(
            "MATCH (t:Table {name: $name})-[:HAS_COLUMN]->(c:Column)-[:MAPS_TO]->(e:Entity) "
            "RETURN DISTINCT e.name AS entity "
            "LIMIT 1",
            name=full_name,
        )
        record = result.single()
        if record:
            info["entity"] = record["entity"]

        # Lineage.
        result = session.run(
            "MATCH path = (t:Table {name: $name})-[:DERIVES_FROM*0..10]->(source:Table) "
            "RETURN nodes(path) AS chain "
            "ORDER BY length(path) DESC "
            "LIMIT 1",
            name=full_name,
        )
        record = result.single()
        if record and record["chain"]:
            info["lineage"] = [{"name": n["name"], "layer": n.get("layer", "")} for n in record["chain"]]

    driver.close()
    return info


# ---------------------------------------------------------------------------
# 4. run_skill: read a skill .md file and execute it
# ---------------------------------------------------------------------------

def run_skill(skill_name: str, params: dict) -> dict:
    """Run a skill from the skills library. For now, only gap_analysis."""
    skill_path = SKILLS_DIR / f"{skill_name}.md"
    if not skill_path.exists():
        available = [f.stem for f in SKILLS_DIR.glob("*.md")]
        return {"error": f"Skill '{skill_name}' not found. Available: {available}"}

    # Read the skill description (for the response).
    skill_text = skill_path.read_text()

    if skill_name == "gap_analysis":
        return _run_gap_analysis(params, skill_text)

    return {"skill": skill_name, "description": skill_text, "note": "Skill exists but has no code handler yet."}


def _run_gap_analysis(params: dict, skill_text: str) -> dict:
    """Check which expected tables exist in the knowledge graph."""
    expected = params.get("expected", [])
    layer = params.get("layer", "silver")

    # It must be a list of names. Plain text like "customers" is a common mistake:
    # Python would loop over it letter by letter and report a gap for each letter.
    is_list_of_names = isinstance(expected, list) and all(isinstance(name, str) for name in expected)
    if not expected or not is_list_of_names:
        return {"error": "'expected' must be a list of table names, for example [\"customers\", \"orders\"]."}

    driver = GraphDatabase.driver(NEO4J_URL)
    found = []
    gaps = []

    with driver.session() as session:
        for name in expected:
            # Look for a table in the given layer.
            full_name = f"{layer}.{name}" if "." not in name else name
            result = session.run(
                "MATCH (t:Table) "
                "WHERE t.name = $name "
                "RETURN t",
                name=full_name,
            )
            record = result.single()
            if record:
                node = record["t"]
                found.append({
                    "table": node["name"],
                    "source": node.get("source", ""),
                    "freshness": node.get("freshness", ""),
                })
            else:
                gaps.append({
                    "name": name,
                    "note": f"No table found as {full_name}.",
                })

    driver.close()
    total = len(expected)
    return {
        "skill": "gap_analysis",
        "layer": layer,
        "found": found,
        "gaps": gaps,
        "summary": f"{len(found)} of {total} tables exist in {layer}. {len(gaps)} gaps.",
    }
