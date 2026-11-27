import asyncio
import json
import config
from database import db
from logger import get_logger
from data_extraction.mcp_client import idealo_session

log = get_logger(__name__)


async def run_full_pipeline(
    categories: list[str] | None = None,
    country: str = config.DEFAULT_COUNTRY,
    products_per_query: int = config.PRODUCTS_PER_QUERY,
) -> None:
    db.init_db()

    selected = {
        cat: queries
        for cat, queries in config.SEARCH_QUERIES.items()
        if categories is None or cat in categories
    }

    seen_refs: set[str] = set()
    total_products_saved = 0

    async with idealo_session() as session:
        for category, queries in selected.items():
            log.info("========== CATEGORY: %s (%d queries) ==========", category, len(queries))

            for query in queries:
                log.info("Searching [%s] '%s'...", category, query)
                try:
                    search_res = await session.call_tool(
                        "search_products",
                        arguments={"query": query, "country": country},
                    )
                    search_data = json.loads(search_res.content[0].text)
                    results = search_data.get("results") or []
                except Exception as exc:
                    log.error("search_products failed for '%s': %s", query, exc)
                    continue

                await asyncio.sleep(config.RATE_LIMIT_DELAY)

                # Pull details + price history for the top N unique products
                for item in results[:products_per_query]:
                    ref = item.get("productRef")
                    if not ref or ref in seen_refs:
                        continue
                    seen_refs.add(ref)

                    name = item.get("name", "Unknown")
                    log.info("  -> Pulling details & price history: %s", name)

                    # 1. Product Details + Top Offers
                    try:
                        det_res = await session.call_tool(
                            "get_product_details",
                            arguments={"productRef": ref, "country": country},
                        )
                        details = json.loads(det_res.content[0].text)
                        db.upsert_product(category, query, country, item, details)
                        db.upsert_offers(ref, details.get("offers") or [])
                        total_products_saved += 1
                    except Exception as exc:
                        log.error("  -> get_product_details failed for '%s': %s", name, exc)

                    await asyncio.sleep(config.RATE_LIMIT_DELAY)

                    # 2. 30-Day Price History
                    try:
                        hist_res = await session.call_tool(
                            "get_product_price_history",
                            arguments={"productRef": ref, "country": country},
                        )
                        history_data = json.loads(hist_res.content[0].text)
                        db.upsert_price_history(ref, country, history_data)
                    except Exception as exc:
                        log.error("  -> get_product_price_history failed for '%s': %s", name, exc)

                    await asyncio.sleep(config.RATE_LIMIT_DELAY)

    log.info("Pipeline complete! Saved %d unique products with offers & 30-day price history.", total_products_saved)


if __name__ == "__main__":
    asyncio.run(run_full_pipeline())