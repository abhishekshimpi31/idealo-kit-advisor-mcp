import html
import json
import re
from bs4 import BeautifulSoup
import pandas as pd

import config
from database import db
from logger import get_logger

log = get_logger(__name__)

OUTPUT_CSV = config.BASE_DIR / "database" / "cleaned_products.csv"
NO_REVIEW_TEXT = "Not yet reviewed by experts"


def clean_html(text: str | None) -> str:
    """Strip HTML tags, unescape entities, and normalize whitespace."""
    if not text or not isinstance(text, str):
        return ""
    unescaped = html.unescape(text)
    plain = BeautifulSoup(unescaped, "html.parser").get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", plain).strip()


def clean_json_list(raw_val) -> str:
    """Parse a JSON list of strings, clean each item, and join with ' | '."""
    if not raw_val:
        return ""
    try:
        items = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
        if isinstance(items, list):
            cleaned = [clean_html(str(x)) for x in items if str(x).strip()]
            return " | ".join(c for c in cleaned if c)
    except Exception:
        pass
    return clean_html(str(raw_val))


def clean_specs(raw_val) -> str:
    """Flatten idealo's nested productSpecification groups into readable text."""
    if not raw_val:
        return ""
    try:
        data = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
        groups = data.get("groups", []) if isinstance(data, dict) else []
        parts = []
        for group in groups:
            g_name = clean_html(group.get("name", ""))
            attrs = []
            for attr in group.get("attributes") or []:
                a_name = clean_html(attr.get("name", ""))
                a_val = clean_html(attr.get("value", ""))
                if a_name and a_val:
                    attrs.append(f"{a_name}: {a_val}")
            if attrs:
                prefix = f"[{g_name}] " if g_name else ""
                parts.append(prefix + "; ".join(attrs))
        return " | ".join(parts)
    except Exception:
        return ""


def clean_test_reports(raw_val) -> str:
    """Extract clean summaries from third-party test reports."""
    if not raw_val:
        return ""
    try:
        reports = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
        if not isinstance(reports, list):
            return ""
        parts = []
        for r in reports:
            provider = clean_html(r.get("providerName", ""))
            rating = clean_html(r.get("ratingValue", ""))
            summary = clean_html(r.get("summaryText") or r.get("shortDescription") or "")
            entry = " - ".join(x for x in (provider, rating, summary) if x)
            if entry:
                parts.append(entry)
        return " | ".join(parts)
    except Exception:
        return ""


def init_cleaned_table() -> None:
    with db.get_connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS products_cleaned (
                product_ref VARCHAR PRIMARY KEY,
                category VARCHAR,
                search_query VARCHAR,
                country VARCHAR,
                name_clean VARCHAR,
                price_eur DOUBLE,
                url VARCHAR,
                image_url VARCHAR,
                total_offer_count INTEGER,
                user_rating DOUBLE,
                user_review_count INTEGER,
                test_grade VARCHAR,
                overview_clean VARCHAR,
                specs_clean VARCHAR,
                pros_clean VARCHAR,
                cons_clean VARCHAR,
                has_expert_review BOOLEAN,
                expert_review_clean VARCHAR,
                test_reports_clean VARCHAR,
                cleaned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def run_cleaning(export_csv: bool = True) -> None:
    init_cleaned_table()

    with db.get_connection() as con:
        rows = con.execute("""
            SELECT
                product_ref, category, search_query, country, name, price_eur,
                url, image_url, total_offer_count, user_rating, user_review_count,
                test_grade, overview_json, specs_json, pros_json, cons_json,
                expert_review_text, test_reports_json
            FROM products
        """).fetchall()

    if not rows:
        log.warning("No rows found in 'products'. Run 'python -m data_extraction.main' first.")
        return

    log.info("Cleaning %d products from DuckDB...", len(rows))
    with_expert = 0
    without_expert = 0

    with db.get_connection() as con:
        for row in rows:
            (
                product_ref, category, search_query, country, name, price_eur,
                url, image_url, total_offer_count, user_rating, user_review_count,
                test_grade, overview_json, specs_json, pros_json, cons_json,
                expert_review_text, test_reports_json,
            ) = row

            name_clean = clean_html(name)
            overview_clean = clean_json_list(overview_json)
            specs_clean = clean_specs(specs_json)
            pros_clean = clean_json_list(pros_json)
            cons_clean = clean_json_list(cons_json)
            test_reports_clean = clean_test_reports(test_reports_json)

            raw_expert = clean_html(expert_review_text)
            if raw_expert:
                has_expert_review = True
                expert_review_clean = raw_expert
                with_expert += 1
            else:
                has_expert_review = False
                expert_review_clean = NO_REVIEW_TEXT
                without_expert += 1

            con.execute(
                """
                INSERT OR REPLACE INTO products_cleaned (
                    product_ref, category, search_query, country, name_clean, price_eur,
                    url, image_url, total_offer_count, user_rating, user_review_count,
                    test_grade, overview_clean, specs_clean, pros_clean, cons_clean,
                    has_expert_review, expert_review_clean, test_reports_clean
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    product_ref, category, search_query, country, name_clean, price_eur,
                    url, image_url, total_offer_count, user_rating, user_review_count,
                    clean_html(test_grade), overview_clean, specs_clean, pros_clean,
                    cons_clean, has_expert_review, expert_review_clean, test_reports_clean,
                ],
            )

    log.info(
        "Cleaning complete! Total: %d | With expert review: %d | Not yet reviewed: %d",
        len(rows), with_expert, without_expert,
    )

    if export_csv:
        with db.get_connection() as con:
            df = con.execute("SELECT * FROM products_cleaned ORDER BY category, name_clean").fetchdf()
        df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
        log.info("Exported cleaned dataset to %s", OUTPUT_CSV)


if __name__ == "__main__":
    run_cleaning(export_csv=True)