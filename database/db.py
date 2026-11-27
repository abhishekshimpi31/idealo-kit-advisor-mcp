from contextlib import contextmanager
import json
import re
import duckdb
import config
from logger import get_logger

log = get_logger(__name__)


@contextmanager
def get_connection():
    con = duckdb.connect(str(config.DB_FILE))
    try:
        yield con
    finally:
        con.close()


def parse_price(price_str: str | float | int | None) -> float | None:
    """Convert '1.059,00 €' or '999.99' into a clean float."""
    if price_str is None:
        return None
    if isinstance(price_str, (int, float)):
        return float(price_str)
    cleaned = re.sub(r"[^\d,\.]", "", str(price_str))
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def init_db() -> None:
    log.info("Initializing structured DuckDB tables at %s", config.DB_FILE)
    with get_connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS products (
                product_ref VARCHAR PRIMARY KEY,
                category VARCHAR,
                search_query VARCHAR,
                country VARCHAR,
                name VARCHAR,
                price_eur DOUBLE,
                url VARCHAR,
                image_url VARCHAR,
                total_offer_count INTEGER,
                user_rating DOUBLE,
                user_review_count INTEGER,
                test_grade VARCHAR,
                overview_json JSON,
                specs_json JSON,
                pros_json JSON,
                cons_json JSON,
                expert_review_text VARCHAR,
                test_reports_json JSON,
                fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS price_history (
                product_ref VARCHAR PRIMARY KEY,
                country VARCHAR,
                current_price_eur DOUBLE,
                min_price_30d_eur DOUBLE,
                max_price_30d_eur DOUBLE,
                avg_price_30d_eur DOUBLE,
                price_change_pct DOUBLE,
                lowest_price_date VARCHAR,
                highest_price_date VARCHAR,
                history_json JSON,
                fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS offers (
                offer_id VARCHAR PRIMARY KEY,
                product_ref VARCHAR,
                shop_name VARCHAR,
                shop_rating DOUBLE,
                price_eur DOUBLE,
                shipping_cost_eur DOUBLE,
                always_free_shipping BOOLEAN,
                free_return_days INTEGER,
                delivery_text VARCHAR,
                payments_json JSON,
                relocator_url VARCHAR,
                fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def upsert_product(category: str, query: str, country: str, search_item: dict, details: dict) -> None:
    reviews_summary = search_item.get("userReviewsSummary") or {}
    test_summary = (details.get("testReports") or {}).get("summary") or search_item.get("testReportsSummary") or {}
    pros_cons = details.get("prosCons") or {}
    expert = details.get("expertReview") or {}
    image_urls = details.get("imageUrls") or []

    with get_connection() as con:
        con.execute(
            """
            INSERT OR REPLACE INTO products (
                product_ref, category, search_query, country, name, price_eur,
                url, image_url, total_offer_count, user_rating, user_review_count,
                test_grade, overview_json, specs_json, pros_json, cons_json,
                expert_review_text, test_reports_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                search_item.get("productRef"),
                category,
                query,
                country,
                details.get("name") or search_item.get("name"),
                parse_price(search_item.get("price")),
                details.get("url") or search_item.get("url"),
                image_urls[0] if image_urls else search_item.get("imageUrl"),
                search_item.get("totalOfferCount"),
                reviews_summary.get("averageRating"),
                reviews_summary.get("totalReviewCount"),
                test_summary.get("grade"),
                json.dumps(details.get("productOverview") or [], ensure_ascii=False),
                json.dumps(details.get("productSpecification") or {}, ensure_ascii=False),
                json.dumps(pros_cons.get("pros") or [], ensure_ascii=False),
                json.dumps(pros_cons.get("cons") or [], ensure_ascii=False),
                expert.get("text") or expert.get("teaser"),
                json.dumps((details.get("testReports") or {}).get("list") or [], ensure_ascii=False),
            ],
        )


def upsert_offers(product_ref: str, offers: list[dict]) -> None:
    if not offers:
        return
    with get_connection() as con:
        for idx, offer in enumerate(offers):
            shop = offer.get("shop") or {}
            rating = shop.get("rating") or {}
            delivery = offer.get("delivery") or {}
            offer_key = offer.get("key") or f"offer_{idx}"
            offer_id = f"{product_ref}::{offer_key}"

            con.execute(
                """
                INSERT OR REPLACE INTO offers (
                    offer_id, product_ref, shop_name, shop_rating, price_eur,
                    shipping_cost_eur, always_free_shipping, free_return_days,
                    delivery_text, payments_json, relocator_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    offer_id,
                    product_ref,
                    shop.get("name"),
                    rating.get("avg"),
                    parse_price(offer.get("price")),
                    parse_price(offer.get("minShippingCost")),
                    offer.get("hasAlwaysFreeShipping"),
                    offer.get("freeReturnDays"),
                    delivery.get("deliveryText"),
                    json.dumps([p.get("name") for p in (offer.get("payments") or [])], ensure_ascii=False),
                    offer.get("relocatorUrl"),
                ],
            )


def upsert_price_history(product_ref: str, country: str, history_payload: dict) -> None:
    trend = history_payload.get("priceTrend")
    if not trend:
        return
    stats = trend.get("statistics") or {}
    with get_connection() as con:
        con.execute(
            """
            INSERT OR REPLACE INTO price_history (
                product_ref, country, current_price_eur, min_price_30d_eur,
                max_price_30d_eur, avg_price_30d_eur, price_change_pct,
                lowest_price_date, highest_price_date, history_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                product_ref,
                country,
                parse_price(stats.get("currentPrice")),
                parse_price(stats.get("minPrice")),
                parse_price(stats.get("maxPrice")),
                parse_price(stats.get("avgPrice")),
                stats.get("priceChangePercent"),
                stats.get("lowestPriceDate"),
                stats.get("highestPriceDate"),
                json.dumps(trend.get("history") or [], ensure_ascii=False),
            ],
        )