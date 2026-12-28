"""
Vector index: embed info cards and store them in Qdrant.

Each table gets one point per column, plus one point for the table itself.
The text that is embedded is a plain-English description: the kind of text
a human or agent would type when searching for data.

For embeddings we use fastembed (from the Qdrant team): a lightweight
library that runs small ONNX models on CPU. No GPU, no external API key.
The model (all-MiniLM-L6-v2, 384 dimensions) downloads once on first use.
"""

import os
import uuid

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PointStruct,
    VectorParams,
)
from fastembed import TextEmbedding

QDRANT_URL = os.environ.get("QDRANT_URL", "http://qdrant:6333")
COLLECTION = "data_catalog"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
VECTOR_SIZE = 384

# One embedder, reused across calls (the model loads once).
_embedder = None


def _get_embedder() -> TextEmbedding:
    global _embedder
    if _embedder is None:
        _embedder = TextEmbedding(model_name=EMBEDDING_MODEL)
    return _embedder


def _get_client() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL)


def _ensure_collection(client: QdrantClient) -> None:
    """Create the collection if it does not exist yet."""
    collections = [c.name for c in client.get_collections().collections]
    if COLLECTION not in collections:
        client.create_collection(
            collection_name=COLLECTION,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )


def _embed(texts: list[str]) -> list[list[float]]:
    """Embed a list of texts. Returns a list of vectors."""
    embedder = _get_embedder()
    # fastembed returns a generator of numpy arrays.
    return [vec.tolist() for vec in embedder.embed(texts)]


def write_to_qdrant(card: dict) -> dict:
    """Embed one table's info card and upsert the points into Qdrant."""
    client = _get_client()
    _ensure_collection(client)

    table = card["table"]
    points = []

    # 1. One point for the table itself.
    table_text = (
        f"Table {table} in the {card.get('layer', 'silver')} layer. "
        f"{card.get('description', '')} "
        f"Source: {card.get('source', '')}. "
        f"Primary key: {card.get('primary_key', '')}. "
        f"Entity: {card.get('entity', '')}."
    )
    table_vec = _embed([table_text])[0]
    points.append(PointStruct(
        id=_point_id(f"table:{table}"),
        vector=table_vec,
        payload={
            "kind": "table",
            "table": table,
            "layer": card.get("layer", "silver"),
            "text": table_text,
            "description": card.get("description", ""),
            "source": card.get("source", ""),
            "primary_key": card.get("primary_key", ""),
            "entity": card.get("entity", ""),
        },
    ))

    # 2. One point per column.
    for col in card.get("columns", []):
        col_text = (
            f"Column {col['name']} in table {table}. "
            f"Type: {col.get('type', 'text')}. "
            f"Nullable: {col.get('nullable', True)}. "
            f"{col.get('description', '')} "
            f"Entity attribute: {col.get('entity_attribute', '')}."
        )
        col_vec = _embed([col_text])[0]
        points.append(PointStruct(
            id=_point_id(f"column:{table}.{col['name']}"),
            vector=col_vec,
            payload={
                "kind": "column",
                "table": table,
                "column": col["name"],
                "type": col.get("type", "text"),
                "text": col_text,
                "description": col.get("description", ""),
                "entity_attribute": col.get("entity_attribute", ""),
            },
        ))

    # First delete this table's old points. Some may be for columns that are gone now.
    client.delete(
        collection_name=COLLECTION,
        points_selector=FilterSelector(
            filter=Filter(must=[FieldCondition(key="table", match=MatchValue(value=table))])
        ),
    )
    # Then write the new ones. Safe to run more than once.
    client.upsert(collection_name=COLLECTION, points=points)
    client.close()
    return {"points_upserted": len(points)}


def _point_id(key: str) -> str:
    """A stable ID from a string key. Qdrant wants an integer or a UUID."""
    # uuid5 always gives the same UUID for the same key.
    # (Python's hash() does not: it changes every time Python starts.)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))
