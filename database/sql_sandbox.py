import threading
from typing import Any
import duckdb
import sqlglot
from sqlglot import exp

import config
from logger import get_logger

log = get_logger(__name__)

# Tables the SQL Agent is allowed to inspect and query
ALLOWED_TABLES = (
    "products_cleaned",
    "products_enriched",
    "price_history",
    "offers",
)

# Function prefixes blocked at the AST level (in addition to enable_external_access = false)
BLOCKED_FUNC_PREFIXES = (
    "read_",
    "glob",
    "parquet_",
    "csv_",
    "json_",
    "duckdb_",
    "pragma_",
    "http_",
    "iceberg_",
    "delta_",
)


class SQLSandboxError(ValueError):
    """Raised when a query violates sandbox security rules."""


def validate_and_clamp_sql(sql: str, max_rows: int = config.SQL_MAX_ROWS) -> str:
    """
    Parse SQL with sqlglot, enforce a single read-only SELECT statement,
    block dangerous functions, and clamp LIMIT to max_rows.
    """
    if not sql or not sql.strip():
        raise SQLSandboxError("SQL query is empty.")

    try:
        parsed = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as exc:
        raise SQLSandboxError(f"SQL syntax error: {exc}") from exc

    if len(parsed) != 1:
        raise SQLSandboxError("Only a single SELECT statement is allowed (no stacked queries).")

    stmt = parsed[0]
    if not isinstance(stmt, exp.Select):
        raise SQLSandboxError(f"Only SELECT statements are allowed; got {type(stmt).__name__}.")

    # Block file-system / introspection functions at the AST level
    for func in stmt.find_all((exp.Func, exp.Anonymous)):
        func_name = (func.sql_name() or "").lower()
        if any(func_name.startswith(prefix) for prefix in BLOCKED_FUNC_PREFIXES):
            raise SQLSandboxError(f"Function '{func_name}' is not allowed in the sandbox.")

    # Enforce or clamp LIMIT
    limit_node = stmt.args.get("limit")
    needs_clamp = True
    if limit_node and isinstance(limit_node.expression, exp.Literal) and limit_node.expression.is_int:
        if int(limit_node.expression.this) <= max_rows:
            needs_clamp = False

    if needs_clamp:
        stmt = stmt.limit(max_rows)

    return stmt.sql(dialect="duckdb")


def run_readonly_sql(
    sql: str,
    max_rows: int = config.SQL_MAX_ROWS,
    timeout_seconds: float = config.SQL_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """
    Execute a validated SELECT query against DuckDB in a locked read-only sandbox.
    Returns a structured dict suitable for the SQL Agent's self-healing loop.
    """
    try:
        safe_sql = validate_and_clamp_sql(sql, max_rows=max_rows)
    except SQLSandboxError as exc:
        log.warning("Sandbox blocked query: %s", exc)
        return {
            "ok": False,
            "rows": [],
            "columns": [],
            "row_count": 0,
            "executed_sql": None,
            "error": str(exc),
        }

    con = duckdb.connect(str(config.DB_FILE), read_only=True)
    timer = threading.Timer(timeout_seconds, con.interrupt)
    try:
        # Lock down filesystem, network, and runtime config before executing user SQL
        con.execute("SET enable_external_access = false;")
        con.execute("SET lock_configuration = true;")

        timer.start()
        cursor = con.execute(safe_sql)
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        raw_rows = cursor.fetchall()
        rows = [dict(zip(columns, row)) for row in raw_rows]

        return {
            "ok": True,
            "rows": rows,
            "columns": columns,
            "row_count": len(rows),
            "executed_sql": safe_sql,
            "error": None,
        }
    except duckdb.InterruptException:
        msg = f"Query exceeded the {timeout_seconds}s timeout and was interrupted."
        log.warning(msg)
        return {
            "ok": False,
            "rows": [],
            "columns": [],
            "row_count": 0,
            "executed_sql": safe_sql,
            "error": msg,
        }
    except Exception as exc:
        log.warning("DuckDB execution error: %s", exc)
        return {
            "ok": False,
            "rows": [],
            "columns": [],
            "row_count": 0,
            "executed_sql": safe_sql,
            "error": str(exc),
        }
    finally:
        timer.cancel()
        con.close()


def get_readonly_schema() -> str:
    """
    Return a compact, read-only schema description of the allowed tables
    for the SQL Agent's system prompt.
    """
    placeholders = ", ".join(f"'{t}'" for t in ALLOWED_TABLES)
    query = f"""
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'main'
          AND table_name IN ({placeholders})
        ORDER BY table_name, ordinal_position
    """
    con = duckdb.connect(str(config.DB_FILE), read_only=True)
    try:
        rows = con.execute(query).fetchall()
    finally:
        con.close()

    tables: dict[str, list[str]] = {}
    for table_name, col_name, data_type in rows:
        tables.setdefault(table_name, []).append(f"{col_name} ({data_type})")

    lines = []
    for table_name in ALLOWED_TABLES:
        cols = tables.get(table_name)
        if cols:
            lines.append(f"Table `{table_name}`: " + ", ".join(cols))
    return "\n".join(lines)


if __name__ == "__main__":
    print("=== 1. Read-Only Schema ===")
    print(get_readonly_schema())

    print("\n=== 2. Valid SELECT (should succeed & clamp LIMIT) ===")
    res_ok = run_readonly_sql(
        "SELECT product_ref, category, name_clean, price_eur FROM products_cleaned LIMIT 500"
    )
    print(f"ok={res_ok['ok']} | row_count={res_ok['row_count']} | sql={res_ok['executed_sql']}")

    print("\n=== 3. Blocked Queries (all should fail safely) ===")
    malicious_queries = [
        "DROP TABLE products_cleaned",
        "SELECT * FROM products_cleaned; DROP TABLE products_cleaned",
        "PRAGMA database_list",
        "SELECT * FROM read_csv_auto('database/enriched_products.csv')",
    ]
    for q in malicious_queries:
        res = run_readonly_sql(q)
        print(f"ok={res['ok']} | error={res['error']}")