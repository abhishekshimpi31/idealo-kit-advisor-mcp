from database.sql_sandbox import run_readonly_sql
from database.qdrant_sandbox import run_readonly_vector_search


def test_hybrid_sql_then_qdrant() -> None:
    budget_eur = 800.0
    buffer_eur = 200.0
    max_price = budget_eur + buffer_eur
    query_text = "compact mirrorless camera for street photography"

    # 1. Fetch candidates from DuckDB Sandbox FIRST
    sql = f"""
        SELECT
            e.product_ref,
            e.name_clean,
            e.brand,
            e.product_type,
            c.price_eur
        FROM products_enriched e
        JOIN products_cleaned c ON e.product_ref = c.product_ref
        WHERE e.category = 'camera'
          AND e.product_type IN ('camera_body', 'camera_kit')
          AND c.price_eur <= {max_price}
        ORDER BY c.price_eur ASC
    """
    sql_res = run_readonly_sql(sql)
    assert sql_res["ok"], f"SQL sandbox failed: {sql_res['error']}"

    sql_rows = sql_res["rows"]
    print(f"=== 1. DuckDB SQL Results (camera_body <= €{max_price:,.0f}) — {len(sql_rows)} rows ===")
    for i, row in enumerate(sql_rows, start=1):
        status = "IN BUDGET" if row["price_eur"] <= budget_eur else "STRETCH"
        print(f"{i}. [{status}] {row['name_clean']} — €{row['price_eur']:,.2f} ({row['brand']})")

    if not sql_rows:
        print("No matching camera bodies found in DuckDB.")
        return

    # Map prices by product_ref and pass ONLY SQL refs to Qdrant
    price_map = {row["product_ref"]: row["price_eur"] for row in sql_rows}
    allowed_refs = list(price_map.keys())

    # 2. Semantic re-rank via Qdrant Sandbox (strictly filtered to SQL refs)
    vec_res = run_readonly_vector_search(
        query_text=query_text,
        allowed_product_refs=allowed_refs,
        top_k=10,
    )
    assert vec_res["ok"], f"Vector sandbox failed: {vec_res['error']}"

    # 3. Deterministic 2-Tier Sort: In-budget first (by score), stretch second (closest to budget)
    in_budget = []
    stretch = []
    for hit in vec_res["results"]:
        price = price_map.get(hit["product_ref"], 0.0)
        hit["price_eur"] = price
        if price <= budget_eur:
            in_budget.append(hit)
        else:
            stretch.append(hit)

    in_budget.sort(key=lambda x: x["score"], reverse=True)
    stretch.sort(key=lambda x: (x["price_eur"] - budget_eur, -x["score"]))
    ranked = in_budget + stretch

    print(f"\n=== 2. Qdrant + 2-Tier Budget Ranked Results (Query: '{query_text}') ===")
    for i, hit in enumerate(ranked, start=1):
        status = "IN BUDGET" if hit["price_eur"] <= budget_eur else "STRETCH"
        print(
            f"{i}. [{status} | score={hit['score']}] {hit['name_clean']} — "
            f"€{hit['price_eur']:,.2f} ({hit['brand']} | {hit['product_type']})"
        )


def test_blocked_requests() -> None:
    print("\n=== 3. Vector Sandbox Guardrails ===")
    for bad_call in [
        {"query_text": "", "category": "camera"},
        {"query_text": "laptop", "category": "invalid_category"},
    ]:
        res = run_readonly_vector_search(**bad_call)
        assert not res["ok"], f"Expected failure for {bad_call}"
        print(f"Blocked cleanly | error={res['error']}")


if __name__ == "__main__":
    test_hybrid_sql_then_qdrant()
    test_blocked_requests()
    print("\nAll hybrid SQL + Qdrant sandbox tests passed.")