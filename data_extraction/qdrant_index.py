import json
import os
import uuid
from typing import Any
import duckdb
import ollama
from fastembed import SparseTextEmbedding
from qdrant_client import QdrantClient, models

import config
from logger import get_logger

log = get_logger(__name__)

_qdrant_client: QdrantClient | None = None
_bm25_model: SparseTextEmbedding | None = None


def get_qdrant_client() -> QdrantClient:
    global _qdrant_client
    if _qdrant_client is None:
        config.QDRANT_PATH.mkdir(parents=True, exist_ok=True)
        _qdrant_client = QdrantClient(path=str(config.QDRANT_PATH))
    return _qdrant_client


def get_bm25_model() -> SparseTextEmbedding:
    """Lightweight, zero-GPU BM25 sparse encoder (100% offline)."""
    global _bm25_model
    if _bm25_model is None:
        _bm25_model = SparseTextEmbedding(model_name="Qdrant/bm25")
    return _bm25_model


def _embed_dense(texts: list[str]) -> list[list[float]]:
    response = ollama.embed(model=config.OLLAMA_EMBED_MODEL, input=texts)
    return response["embeddings"]


def _embed_bm25(texts: list[str]) -> list[models.SparseVector]:
    bm25 = get_bm25_model()
    return [
        models.SparseVector(
            indices=emb.indices.tolist(),
            values=emb.values.tolist(),
        )
        for emb in bm25.embed(texts)
    ]


def _product_ref_to_uuid(product_ref: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, product_ref))


def _format_json_list(raw_val: Any) -> str:
    if not raw_val:
        return ""
    try:
        parsed = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
        if isinstance(parsed, list):
            return ", ".join(str(x) for x in parsed if str(x).strip())
    except Exception:
        pass
    return str(raw_val)


def _build_document_text(row: dict[str, Any]) -> str:
    """
    Focused retrieval text centered on `short_description` and `use_cases_json`,
    anchored with product name, brand, and compatibility tags.
    """
    use_cases = _format_json_list(row.get("use_cases_json"))
    compat = _format_json_list(row.get("compatibility_tags_json"))
    parts = [
        f"Product: {row.get('name_clean') or ''}",
        f"Brand: {row.get('brand') or ''}",
        f"Type: {row.get('product_type') or ''}",
    ]
    if use_cases:
        parts.append(f"Use Cases: {use_cases}")
    if compat:
        parts.append(f"Compatibility: {compat}")
    if row.get("short_description"):
        parts.append(f"Description: {row['short_description']}")
    return " | ".join(parts)


def build_point_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Single source of truth for the Qdrant point payload."""
    return {
        "product_ref": row["product_ref"],
        "category": row["category"],
        "name_clean": row["name_clean"],
        "brand": row["brand"],
        "product_type": row["product_type"],
        "has_expert_review": bool(row["has_expert_review"]),
        "short_description": row.get("short_description") or "",
    }


def build_index(batch_size: int = 16) -> int:
    if os.getenv("ALLOW_QDRANT_WRITE", "false").lower() != "true":
        raise PermissionError(
            "Blocked: Qdrant write operations require ALLOW_QDRANT_WRITE=true."
        )

    con = duckdb.connect(str(config.DB_FILE), read_only=True)
    try:
        cursor = con.execute("""
            SELECT
                product_ref,
                category,
                name_clean,
                brand,
                product_type,
                use_cases_json,
                compatibility_tags_json,
                short_description,
                has_expert_review
            FROM products_enriched
            ORDER BY category, name_clean
        """)
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, r)) for r in cursor.fetchall()]
    finally:
        con.close()

    if not rows:
        log.warning("No rows found in `products_enriched`.")
        return 0

    documents = [_build_document_text(row) for row in rows]

    log.info("Computing dense (%s) + sparse (BM25) vectors for %d products...", config.OLLAMA_EMBED_MODEL, len(rows))
    dense_vectors: list[list[float]] = []
    for i in range(0, len(documents), batch_size):
        dense_vectors.extend(_embed_dense(documents[i : i + batch_size]))

    sparse_vectors = _embed_bm25(documents)
    vector_size = len(dense_vectors[0])

    client = get_qdrant_client()
    if client.collection_exists(config.QDRANT_COLLECTION):
        client.delete_collection(config.QDRANT_COLLECTION)

    client.create_collection(
        collection_name=config.QDRANT_COLLECTION,
        vectors_config={
            "dense": models.VectorParams(
                size=vector_size,
                distance=models.Distance.COSINE,
            )
        },
        sparse_vectors_config={
            "bm25": models.SparseVectorParams(
                modifier=models.Modifier.IDF,
            )
        },
    )

    points = [
        models.PointStruct(
            id=_product_ref_to_uuid(row["product_ref"]),
            vector={
                "dense": d_vec,
                "bm25": s_vec,
            },
            payload=build_point_payload(row),
        )
        for row, d_vec, s_vec in zip(rows, dense_vectors, sparse_vectors)
    ]

    client.upsert(collection_name=config.QDRANT_COLLECTION, points=points)
    log.info(
        "Indexed %d hybrid points into Qdrant '%s' (dense_dim=%d + bm25).",
        len(points),
        config.QDRANT_COLLECTION,
        vector_size,
    )
    return len(points)


if __name__ == "__main__":
    build_index()