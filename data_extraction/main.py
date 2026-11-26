import asyncio
import config
from database import db
from logger import get_logger
from data_extraction.mcp_client import idealo_session

log = get_logger(__name__)


async def run_batch_pull(
    categories: list[str] | None = None,
    country: str = config.DEFAULT_COUNTRY,
) -> None:
    db.init_db()

    selected = {
        cat: queries
        for cat, queries in config.SEARCH_QUERIES.items()
        if categories is None or cat in categories
    }
    total_queries = sum(len(q) for q in selected.values())

    async with idealo_session() as session:
        tools_response = await session.list_tools()
        log.info("Connected! Tools: %s", [t.name for t in tools_response.tools])

        current = 0
        success_count = 0

        for category, queries in selected.items():
            log.info("=== Starting category: %s (%d queries) ===", category, len(queries))
            for query in queries:
                current += 1
                log.info("[%d/%d] [%s] Searching '%s' (%s)...", current, total_queries, category, query, country)
                try:
                    response = await session.call_tool(
                        "search_products",
                        arguments={"query": query, "country": country},
                    )
                    payload_text = response.content[0].text
                    db.save_raw_search(category, query, country, payload_text)
                    success_count += 1
                except Exception as exc:
                    log.error("Failed [%s] '%s': %s", category, query, exc)

                await asyncio.sleep(config.RATE_LIMIT_DELAY)

        log.info("Batch complete: %d/%d queries saved to DuckDB.", success_count, total_queries)


if __name__ == "__main__":
    asyncio.run(run_batch_pull())