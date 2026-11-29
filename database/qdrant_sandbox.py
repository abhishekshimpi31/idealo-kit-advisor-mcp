from typing import Any
import ollama
from fastembed import SparseTextEmbedding
from qdrant_client import QdrantClient, models

import config
from logger import get_logger

log = get_logger(__name__)

MAX_VECTOR_TOP_K = 20
MAX_QUERY_CHARS = 500
ALLOWED_CATEGORIES = frozenset({"camera", "pc_building", "home_espresso"})

__client: QdrantClient | None = None
__bm25_model: SparseTextEmbedding | None = None


class VectorSandboxError(ValueError):
    """Raised when a vector search request violates sandbox rules."""


def _get_private_client() -> QdrantClient:
    global __client
    if __client is None:
        if not config.QDRANT_PATH.exists():
            raise VectorSandboxError(
                "Vector index does not exist yet. Run `data_extraction.qdrant_index` first."
            )
        __client = QdrantClient(path=str(config.QDRANT_PATH))
    return __client


def _get_private_bm25() -> SparseTextEmbedding:
    global __bm25_model
    if __bm25_model is None:
        __bm25_model = SparseTextEmbedding(model_name="Qdrant/bm25")
    return __bm25_model


def _validate_inputs(
    query_text: str,
    allowed_product_refs: list[str] | None,
    category: str | None,
    top_k: int,
) -> tuple[str, list[str] | None, str | None, int]:
    if not query_text or not isinstance(query_text, str) or not query_text.strip():
        raise VectorSandboxError("Search query_text must be a non-empty string.")

    clean_query = query_text.strip()[:MAX_QUERY_CHARS]
    safe_top_k = max(1, min(int(top_k), MAX_VECTOR_TOP_K))

    clean_category: str | None = None
    if category is not None:
        clean_category = category.strip().lower()
        if clean_category not in ALLOWED_CATEGORIES:
            raise VectorSandboxError(
                f"Invalid category '{category}'. Allowed: {sorted(ALLOWED_CATEGORIES)}"
            )

    clean_refs: list[str] | None = None
    if allowed_product_refs is not None:
        clean_refs = [str(r).strip() for r in allowed_product_refs if str(r).strip()]

    return clean_query, clean_refs, clean_category, safe_top_k


def run_readonly_vector_search(
    query_text: str,
    allowed_product_refs: list[str] | None = None,
    category: str | None = None,
    top_k: int = 10,
) -> dict[str, Any]:
    """
    Sandboxed, read-only HYBRID search (Dense bge-m3 + Sparse BM25 + RRF Fusion).
    - Normal mode: strictly restricted to `allowed_product_refs` from the SQL Agent.
    - Fallback mode (allowed_product_refs=None): searches catalog (optionally by `category`).
    """
    try:
        clean_query, clean_refs, clean_category, safe_top_k = _validate_inputs(
            query_text, allowed_product_refs, category, top_k
        )
    except VectorSandboxError as exc:
        log.warning("Vector sandbox blocked request: %s", exc)
        return {"ok": False, "mode": "blocked", "results": [], "count": 0, "error": str(exc)}

    if clean_refs is not None and len(clean_refs) == 0:
        return {"ok": True, "mode": "filtered", "results": [], "count": 0, "error": None}

    mode = "filtered" if clean_refs is not None else "fallback"

    try:
        # 1. Dense query vector (Ollama bge-m3)
        dense_query = ollama.embed(model=config.OLLAMA_EMBED_MODEL, input=[clean_query])["embeddings"][0]

        # 2. Sparse BM25 query vector (FastEmbed Qdrant/bm25)
        bm25_emb = next(_get_private_bm25().query_embed([clean_query]))
        sparse_query = models.SparseVector(
            indices=bm25_emb.indices.tolist(),
            values=bm25_emb.values.tolist(),
        )

        # 3. Build strict filter
        conditions = []
        if clean_refs is not None:
            conditions.append(
                models.FieldCondition(
                    key="product_ref",
                    match=models.MatchAny(any=clean_refs),
                )
            )
        elif clean_category:
            conditions.append(
                models.FieldCondition(
                    key="category",
                    match=models.MatchValue(value=clean_category),
                )
            )
        query_filter = models.Filter(must=conditions) if conditions else None

        # 4. Hybrid Prefetch + Reciprocal Rank Fusion (RRF)
        prefetch_limit = max(safe_top_k * 2, 20)
        client = _get_private_client()
        response = client.query_points(
            collection_name=config.QDRANT_COLLECTION,
            prefetch=[
                models.Prefetch(
                    query=dense_query,
                    using="dense",
                    filter=query_filter,
                    limit=prefetch_limit,
                ),
                models.Prefetch(
                    query=sparse_query,
                    using="bm25",
                    filter=query_filter,
                    limit=prefetch_limit,
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=safe_top_k,
            with_payload=True,
        )

        results = []
        for pt in response.points:
            payload = pt.payload or {}
            results.append(
                {
                    "product_ref": payload.get("product_ref"),
                    "score": round(float(pt.score), 4),
                    "category": payload.get("category"),
                    "name_clean": payload.get("name_clean"),
                    "brand": payload.get("brand"),
                    "product_type": payload.get("product_type"),
                    "has_expert_review": bool(payload.get("has_expert_review", False)),
                    "short_description": payload.get("short_description", ""),
                }
            )

        return {"ok": True, "mode": mode, "results": results, "count": len(results), "error": None}
    except Exception as exc:
        log.warning("Vector sandbox execution error: %s", exc)
        return {"ok": False, "mode": mode, "results": [], "count": 0, "error": str(exc)}