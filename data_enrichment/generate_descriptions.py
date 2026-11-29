import argparse
import json
import time
from datetime import datetime, timezone
from typing import Any

import duckdb
from openai import APIError, OpenAI, RateLimitError
from pydantic import BaseModel, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

import config
from logger import get_logger
from prompts.enrichment_prompts import CATEGORY_PRODUCT_TYPES, get_enrichment_system_prompt

log = get_logger(__name__)


class EnrichedProductOutput(BaseModel):
    brand: str = Field(
        ...,
        description="Official manufacturer/brand name (e.g., 'Sony', 'Fujifilm', 'AMD', 'Sage', 'SanDisk').",
    )
    product_type: str = Field(
        ...,
        description="Exact product_type chosen strictly from the category's allowed list.",
    )
    use_cases: list[str] = Field(
        ...,
        min_length=2,
        max_length=6,
        description="3-6 concise lowercase use-case phrases.",
    )
    compatibility_tags: list[str] = Field(
        default_factory=list,
        description="Concrete mounts, sockets, standards, or compatibility tags.",
    )
    short_description: str = Field(
        ...,
        description="80-220 word grounded product summary for hybrid search.",
    )


def _get_client() -> OpenAI:
    if not config.LLM_API_KEY:
        raise RuntimeError("LLM_API_KEY is missing in .env.")
    return OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY)


@retry(
    retry=retry_if_exception_type((RateLimitError, APIError)),
    wait=wait_exponential(multiplier=2, min=4, max=60),
    stop=stop_after_attempt(config.LLM_MAX_RETRIES),
    reraise=True,
)
def _enrich_single_product(
    client: OpenAI,
    model: str,
    row: dict[str, Any],
) -> EnrichedProductOutput:
    category = row["category"]
    system_prompt = get_enrichment_system_prompt(category)

    user_payload = {
        "name_clean": row.get("name_clean"),
        "category": category,
        "price_eur": row.get("price_eur"),
        "user_rating": row.get("user_rating"),
        "user_review_count": row.get("user_review_count"),
        "test_grade": row.get("test_grade"),
        "has_expert_review": bool(row.get("has_expert_review")),
        "overview_clean": (row.get("overview_clean") or "")[:800],
        "specs_clean": (row.get("specs_clean") or "")[:1200],
        "pros_clean": (row.get("pros_clean") or "")[:500],
        "cons_clean": (row.get("cons_clean") or "")[:500],
        "expert_review_clean": (row.get("expert_review_clean") or "")[:1000],
    }

    completion = client.beta.chat.completions.parse(
        model=model,
        temperature=0.0,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format=EnrichedProductOutput,
    )
    parsed = completion.choices[0].message.parsed
    if parsed is None:
        raise ValueError("Model returned empty structured output.")

    # Hard guard: validate product_type against the category allowlist
    allowed = CATEGORY_PRODUCT_TYPES[category]
    if parsed.product_type not in allowed:
        log.warning(
            "Invalid product_type '%s' for %s (%s). Falling back to '%s'.",
            parsed.product_type,
            row["name_clean"],
            category,
            allowed[-1],
        )
        parsed.product_type = allowed[-1]

    return parsed


def run_enrichment(
    model: str,
    limit: int | None = None,
    force: bool = False,
    delay_seconds: float = 1.5,
) -> None:
    client = _get_client()
    con = duckdb.connect(str(config.DB_FILE))

    try:
        where_clause = "" if force else "WHERE e.model_used IS DISTINCT FROM ?"
        params = [] if force else [model]

        query = f"""
            SELECT
                c.product_ref,
                c.category,
                c.name_clean,
                c.price_eur,
                c.user_rating,
                c.user_review_count,
                c.test_grade,
                c.overview_clean,
                c.specs_clean,
                c.pros_clean,
                c.cons_clean,
                c.has_expert_review,
                c.expert_review_clean
            FROM products_cleaned c
            LEFT JOIN products_enriched e ON c.product_ref = e.product_ref
            {where_clause}
            ORDER BY c.category, c.name_clean
        """
        if limit:
            query += f" LIMIT {int(limit)}"

        cursor = con.execute(query, params)
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, r)) for r in cursor.fetchall()]

        if not rows:
            log.info("All products are already enriched with model '%s'. Use --force to re-run.", model)
            return

        log.info("Enriching %d products with '%s' (delay=%.1fs)...", len(rows), model, delay_seconds)

        for idx, row in enumerate(rows, start=1):
            try:
                result = _enrich_single_product(client, model, row)
                now_iso = datetime.now(timezone.utc).isoformat()

                con.execute(
                    """
                    INSERT OR REPLACE INTO products_enriched (
                        product_ref,
                        category,
                        name_clean,
                        brand,
                        product_type,
                        use_cases_json,
                        compatibility_tags_json,
                        short_description,
                        has_expert_review,
                        model_used,
                        enriched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        row["product_ref"],
                        row["category"],
                        row["name_clean"],
                        result.brand,
                        result.product_type,
                        json.dumps(result.use_cases, ensure_ascii=False),
                        json.dumps(result.compatibility_tags, ensure_ascii=False),
                        result.short_description,
                        bool(row["has_expert_review"]),
                        model,
                        now_iso,
                    ],
                )
                print(
                    f"[{idx}/{len(rows)}] {row['category']} | {result.product_type:<18} | {result.brand:<12} | {row['name_clean']}"
                )
            except Exception as exc:
                log.error("Failed on %s (%s): %s", row["name_clean"], row["product_ref"], exc)

            if idx < len(rows):
                time.sleep(delay_seconds)

        con.execute(
            f"COPY products_enriched TO '{config.ENRICHED_CSV_FILE.as_posix()}' (HEADER, DELIMITER ',')"
        )
        log.info("Exported updated catalog to %s", config.ENRICHED_CSV_FILE)
    finally:
        con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Enrich idealo catalog using Gemini (OpenAI-compat SDK).")
    parser.add_argument("--model", default=config.LLM_FAST_MODEL, help="Model name from .env/config.")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap for dry-run testing (e.g. 5).")
    parser.add_argument("--force", action="store_true", help="Re-enrich even if already enriched by this model.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds between calls to respect free-tier RPM.")
    args = parser.parse_args()

    run_enrichment(model=args.model, limit=args.limit, force=args.force, delay_seconds=args.delay)