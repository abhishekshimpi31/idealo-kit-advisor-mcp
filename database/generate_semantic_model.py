import json
from typing import Any
import duckdb

import config
from logger import get_logger

log = get_logger(__name__)

OUTPUT_PATH = config.BASE_DIR / "database" / "semantic_model.json"

# Whitelist only the tables the SQL Agent is allowed to query (excludes raw/staging tables)
ALLOWED_SQL_TABLES = ("products_cleaned", "products_enriched", "price_history", "product_offers")

# Curated business metadata that cannot be inferred from SQL types alone
TABLE_DESCRIPTIONS: dict[str, dict[str, Any]] = {
    "products_cleaned": {
        "purpose": "Core product catalog with live prices, ratings, offer counts, and cleaned text specs.",
        "primary_key": "product_ref",
        "key_columns": {
            "product_ref": "Unique product ID (use for JOINs and always include in SELECT).",
            "price_eur": "Current lowest price in EUR (DOUBLE). Use for budget filtering.",
            "user_rating": "Average user rating (1.0 to 5.0, may be NULL).",
            "user_review_count": "Number of user reviews.",
            "test_grade": "German expert test grade string (e.g., 'gut (1,8)'), NULL if none.",
            "has_expert_review": "BOOLEAN indicating whether an expert test review exists.",
            "total_offer_count": "Number of shops selling this product on idealo DE.",
        },
    },
    "products_enriched": {
        "purpose": "LLM-enriched classification, brand, use cases, compatibility tags, and search summaries.",
        "primary_key": "product_ref",
        "key_columns": {
            "product_ref": "Foreign key matching products_cleaned.product_ref.",
            "category": "Top-level domain ('camera', 'pc_building', 'home_espresso').",
            "brand": "Normalized manufacturer name (e.g., 'Sony', 'Fujifilm', 'AMD').",
            "product_type": "Strict granular type (e.g., 'camera_body', 'camera_kit', 'lens', 'gpu').",
            "use_cases_json": "JSON array string of lowercase use-case tags.",
            "compatibility_tags_json": "JSON array string of mounts/sockets/standards.",
            "short_description": "Grounded 80-220 word summary.",
        },
    },
    "price_history": {
        "purpose": "30-day price summary per product for dip detection (1 row per product).",
        "primary_key": "product_ref",
        "key_columns": {
            "product_ref": "Foreign key matching products_cleaned.product_ref.",
            "min_price_30d_eur": "Lowest price in the last 30 days (EUR).",
            "avg_price_30d_eur": "Average price in the last 30 days (EUR).",
            "price_change_pct": "Percentage price change over 30 days.",
        },
    },
    "product_offers": {
        "purpose": "Individual shop offers, shipping costs, and delivery times per product.",
        "primary_key": "product_ref",
        "key_columns": {
            "product_ref": "Foreign key matching products_cleaned.product_ref.",
        },
    },
}

JOIN_RELATIONSHIPS = [
    {
        "left_table": "products_enriched",
        "right_table": "products_cleaned",
        "join_key": "product_ref",
        "join_type": "INNER JOIN",
        "note": "Join when filtering by product_type/brand AND price_eur/user_rating.",
    },
    {
        "left_table": "products_enriched",
        "right_table": "price_history",
        "join_key": "product_ref",
        "join_type": "LEFT JOIN",
        "note": "Join when the user asks about deals, price drops, or 30-day lows.",
    },
]

SQL_GENERATION_RULES = [
    "Dialect is DuckDB SQL. Generate ONLY a single read-only SELECT statement.",
    "ALWAYS include `e.product_ref`, `e.name_clean`, `e.brand`, `e.product_type`, and `c.price_eur` in the SELECT clause.",
    "When a user asks for a general camera (e.g., 'mirrorless camera', 'camera for street photography') without specifying 'body only', filter with `e.product_type IN ('camera_body', 'camera_kit')`.",
    "Never guess `product_type` or `category` names — use ONLY the exact values listed in `valid_enum_values`.",
    "Use case-insensitive matching (`ILIKE`) for brand or name searches (e.g., `e.brand ILIKE 'sony'`).",
    "Filter prices using `c.price_eur IS NOT NULL AND c.price_eur <= <max_price_with_buffer>`.",
    "Always include `LIMIT 20` (never exceed 20 rows).",
]

SQL_PROMPT_IGNORED_COLUMNS = frozenset({
    "search_query", "country", "url", "image_url",
    "overview_clean", "specs_clean", "pros_clean", "cons_clean",
    "expert_review_clean", "test_reports_clean", "cleaned_at",
    "short_description", "model_used", "enriched_at",
    "history_json", "fetched_at", "lowest_price_date", "highest_price_date",
})


def _get_existing_allowed_tables(con: duckdb.DuckDBPyConnection) -> list[str]:
    rows = con.execute("""
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        ORDER BY table_name
    """).fetchall()
    existing = {r[0] for r in rows}
    return [t for t in ALLOWED_SQL_TABLES if t in existing]


def _inspect_table(con: duckdb.DuckDBPyConnection, table_name: str) -> dict[str, Any]:
    cols = con.execute(
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'main' AND table_name = ?
        ORDER BY ordinal_position
        """,
        [table_name],
    ).fetchall()

    row_count = con.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
    meta = TABLE_DESCRIPTIONS.get(table_name, {})
    col_notes = meta.get("key_columns", {})

    columns_info = []
    for col_name, data_type in cols:
        if col_name in SQL_PROMPT_IGNORED_COLUMNS:
            continue
        entry = {"name": col_name, "type": data_type}
        if col_name in col_notes:
            entry["description"] = col_notes[col_name]
        columns_info.append(entry)

    return {
        "purpose": meta.get("purpose", ""),
        "primary_key": meta.get("primary_key", ""),
        "row_count": row_count,
        "columns": columns_info,
    }


def _extract_valid_enums(con: duckdb.DuckDBPyConnection, tables: list[str]) -> dict[str, Any]:
    enums: dict[str, Any] = {}
    if "products_enriched" not in tables:
        return enums

    # Product types grouped by category
    cat_types = con.execute("""
        SELECT category, product_type, COUNT(*) AS cnt
        FROM products_enriched
        GROUP BY category, product_type
        ORDER BY category, cnt DESC
    """).fetchall()

    by_category: dict[str, list[str]] = {}
    for cat, ptype, _ in cat_types:
        by_category.setdefault(cat, []).append(ptype)
    enums["product_types_by_category"] = by_category

    # Distinct brands per category
    cat_brands = con.execute("""
        SELECT DISTINCT category, brand
        FROM products_enriched
        WHERE brand IS NOT NULL AND TRIM(brand) <> ''
        ORDER BY category, brand
    """).fetchall()

    brands_by_cat: dict[str, list[str]] = {}
    for cat, brand in cat_brands:
        brands_by_cat.setdefault(cat, []).append(brand)
    enums["brands_by_category"] = brands_by_cat

    # Price bounds per category
    if "products_cleaned" in tables:
        price_bounds = con.execute("""
            SELECT
                category,
                ROUND(MIN(price_eur), 2) AS min_eur,
                ROUND(MAX(price_eur), 2) AS max_eur
            FROM products_cleaned
            WHERE price_eur IS NOT NULL
            GROUP BY category
            ORDER BY category
        """).fetchall()
        enums["price_range_eur_by_category"] = {
            cat: {"min": mn, "max": mx} for cat, mn, mx in price_bounds
        }

    return enums


def generate_semantic_model() -> dict[str, Any]:
    con = duckdb.connect(str(config.DB_FILE), read_only=True)
    try:
        tables = _get_existing_allowed_tables(con)
        model = {
            "_comment": "Auto-generated semantic model for the SQL Agent. Re-run `python -m database.generate_semantic_model` after schema or enrichment changes.",
            "dialect": "DuckDB SQL",
            "tables": {t: _inspect_table(con, t) for t in tables},
            "joins": JOIN_RELATIONSHIPS,
            "valid_enum_values": _extract_valid_enums(con, tables),
            "sql_generation_rules": SQL_GENERATION_RULES,
        }
    finally:
        con.close()

    OUTPUT_PATH.write_text(
        json.dumps(model, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    log.info("Generated semantic model at %s (%d tables).", OUTPUT_PATH, len(tables))
    return model


def load_semantic_model_for_prompt(category: str | None = None) -> str:
    """
    Render a token-efficient schema prompt (~350-450 tokens).
    If `category` is provided, only includes enums/brands for that category.
    """
    if not OUTPUT_PATH.exists():
        generate_semantic_model()

    model = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    lines: list[str] = ["DIALECT: DuckDB SQL (read-only SELECT only)"]

    # 1. Compact table definitions
    lines.append("\nTABLES:")
    for tname, tinfo in model["tables"].items():
        cols = []
        for c in tinfo["columns"]:
            desc = f" -- {c['description']}" if "description" in c else ""
            cols.append(f"  - {c['name']} ({c['type']}){desc}")
        lines.append(f"{tname} (PK: {tinfo['primary_key']}, rows: {tinfo['row_count']}):")
        lines.extend(cols)

    # 2. Joins
    lines.append("\nJOINS:")
    for j in model["joins"]:
        lines.append(
            f"  - {j['left_table']} {j['join_type']} {j['right_table']} "
            f"ON {j['join_key']} ({j['note']})"
        )

    # 3. Category-scoped enums (cuts ~66% of enum tokens)
    enums = model.get("valid_enum_values", {})
    ptypes_map = enums.get("product_types_by_category", {})
    brands_map = enums.get("brands_by_category", {})
    prices_map = enums.get("price_range_eur_by_category", {})

    target_cats = [category] if (category and category in ptypes_map) else list(ptypes_map.keys())
    lines.append("\nVALID VALUES:")
    for cat in target_cats:
        ptypes = ", ".join(ptypes_map.get(cat, []))
        brands = ", ".join(brands_map.get(cat, []))
        prange = prices_map.get(cat, {})
        lines.append(
            f"  [{cat}] product_type: [{ptypes}] | brands: [{brands}] "
            f"| price_eur: {prange.get('min')}..{prange.get('max')}"
        )

    # 4. Core rules
    lines.append("\nRULES:")
    for rule in model["sql_generation_rules"]:
        lines.append(f"  - {rule}")

    return "\n".join(lines)


if __name__ == "__main__":
    model = generate_semantic_model()
    print(f"Saved semantic model to: {OUTPUT_PATH}")
    print(f"Tables included: {list(model['tables'].keys())}")
    for cat, ptypes in model["valid_enum_values"].get("product_types_by_category", {}).items():
        print(f"  {cat}: {ptypes}")