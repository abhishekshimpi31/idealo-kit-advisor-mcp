import argparse
import json
from ollama import chat
import pandas as pd

import config
from database import db
from data_extraction.schemas import ProductEnrichment
from logger import get_logger
from prompts.enrichment_prompts import (
    ENRICHMENT_SYSTEM_PROMPT,
    ENRICHMENT_USER_TEMPLATE,
)

log = get_logger(__name__)


def init_enriched_table() -> None:
    with db.get_connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS products_enriched (
                product_ref VARCHAR PRIMARY KEY,
                category VARCHAR,
                name_clean VARCHAR,
                brand VARCHAR,
                product_type VARCHAR,
                use_cases_json JSON,
                compatibility_tags_json JSON,
                short_description VARCHAR,
                has_expert_review BOOLEAN,
                model_used VARCHAR,
                enriched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def fetch_pending_products(limit: int | None = None) -> list[dict]:
    """Fetch cleaned products that have not been enriched yet (resume-safe)."""
    query = """
        SELECT
            c.product_ref, c.category, c.name_clean, c.price_eur,
            c.user_rating, c.user_review_count, c.test_grade,
            c.has_expert_review, c.overview_clean, c.specs_clean,
            c.pros_clean, c.cons_clean, c.expert_review_clean,
            c.test_reports_clean
        FROM products_cleaned c
        LEFT JOIN products_enriched e
            ON c.product_ref = e.product_ref
        WHERE e.product_ref IS NULL
        ORDER BY c.category, c.name_clean
    """
    if limit:
        query += f" LIMIT {int(limit)}"

    with db.get_connection() as con:
        df = con.execute(query).fetchdf()
    return df.to_dict(orient="records")


def enrich_single_product(record: dict) -> ProductEnrichment:
    """Run sandboxed Ollama inference with strict Pydantic JSON schema."""
    system_prompt = ENRICHMENT_SYSTEM_PROMPT.format(max_words=config.ENRICH_MAX_WORDS)
    user_prompt = ENRICHMENT_USER_TEMPLATE.format(
        category=record.get("category") or "Unknown",
        name_clean=record.get("name_clean") or "Unknown",
        price_eur=record.get("price_eur") or "N/A",
        user_rating=record.get("user_rating") or "N/A",
        user_review_count=record.get("user_review_count") or 0,
        test_grade=record.get("test_grade") or "None",
        has_expert_review=record.get("has_expert_review"),
        overview_clean=record.get("overview_clean") or "None",
        specs_clean=(record.get("specs_clean") or "None")[:2500],  # Keep context focused
        pros_clean=record.get("pros_clean") or "None",
        cons_clean=record.get("cons_clean") or "None",
        expert_review_clean=(record.get("expert_review_clean") or "Not yet reviewed by experts")[:2000],
        test_reports_clean=(record.get("test_reports_clean") or "None")[:1500],
    )

    response = chat(
        model=config.OLLAMA_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        format=ProductEnrichment.model_json_schema(),
        think=False,
        options={"temperature": config.OLLAMA_TEMPERATURE},
    )
    return ProductEnrichment.model_validate_json(response.message.content)


def save_enrichment(record: dict, enriched: ProductEnrichment) -> None:
    with db.get_connection() as con:
        con.execute(
            """
            INSERT OR REPLACE INTO products_enriched (
                product_ref, category, name_clean, brand, product_type,
                use_cases_json, compatibility_tags_json, short_description,
                has_expert_review, model_used
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                record["product_ref"],
                record["category"],
                record["name_clean"],
                enriched.brand,
                enriched.product_type,
                json.dumps(enriched.use_cases, ensure_ascii=False),
                json.dumps(enriched.compatibility_tags, ensure_ascii=False),
                enriched.short_description,
                bool(record["has_expert_review"]),
                config.OLLAMA_MODEL,
            ],
        )


def export_enriched_csv() -> None:
    with db.get_connection() as con:
        df = con.execute("SELECT * FROM products_enriched ORDER BY category, name_clean").fetchdf()
    if not df.empty:
        df.to_csv(config.ENRICHED_CSV_FILE, index=False, encoding="utf-8-sig")
        log.info("Exported %d enriched products to %s", len(df), config.ENRICHED_CSV_FILE)


def run_enrichment(limit: int | None = None) -> None:
    init_enriched_table()
    pending = fetch_pending_products(limit=limit)

    if not pending:
        log.info("All cleaned products are already enriched!")
        export_enriched_csv()
        return

    log.info(
        "Starting Agent 3 enrichment for %d products using Ollama model '%s'...",
        len(pending),
        config.OLLAMA_MODEL,
    )

    success = 0
    for idx, record in enumerate(pending, start=1):
        name = record.get("name_clean", "Unknown")
        log.info("[%d/%d] Enriching [%s] %s...", idx, len(pending), record.get("category"), name)
        try:
            enriched = enrich_single_product(record)
            save_enrichment(record, enriched)
            success += 1
        except Exception as exc:
            log.error("Failed to enrich '%s': %s", name, exc)

    log.info("Enrichment run finished: %d/%d succeeded.", success, len(pending))
    export_enriched_csv()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Agent 3 offline product enrichment.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of products to process.")
    args = parser.parse_args()
    run_enrichment(limit=args.limit)