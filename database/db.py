from contextlib import contextmanager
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


def init_db() -> None:
    log.info("Initializing DuckDB at %s", config.DB_FILE)
    with get_connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS raw_searches (
                fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                category VARCHAR,
                search_query VARCHAR,
                country VARCHAR,
                raw_json JSON
            )
        """)


def save_raw_search(category: str, query: str, country: str, raw_json: str) -> int:
    with get_connection() as con:
        con.execute(
            """
            INSERT INTO raw_searches (category, search_query, country, raw_json)
            VALUES (?, ?, ?, ?)
            """,
            [category, query, country, raw_json],
        )
        total = con.execute("SELECT COUNT(*) FROM raw_searches").fetchone()[0]
    log.info("Saved [%s] '%s' (%s). Total rows: %d", category, query, country, total)
    return total