from typing import Any

from agents.advisor import generate_advisor_reply
from agents.router import route_user_message
from agents.session_state import ProductCandidate, SessionState
from agents.sql_agent import generate_sql_query
from database.qdrant_sandbox import run_readonly_vector_search
from database.sql_sandbox import run_readonly_sql
from agents.guardrails import evaluate_user_input
from finance.budget_buffer import (
    calculate_budget_buffer,
    rank_candidates_by_budget_and_relevance,
)
from finance.kit_planner import build_staged_kit_plan
from logger import get_logger
from langsmith import traceable

log = get_logger(__name__)

COMPLEMENTARY_TYPES: dict[str, list[str]] = {
    "camera": ["lens", "sd_card", "camera_bag"],
    "home_espresso": ["coffee_grinder", "scale", "tamper_or_tool"],
    "pc_building": ["cpu", "motherboard", "ram", "ssd_storage", "psu"],
}

@traceable(name="duckdb_parent_hydration", run_type="retriever")
def _hydrate_parent_records(
    product_refs: list[str],
    scores_by_ref: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """
    Parent-Child Hydration:
    Given child product_refs from Qdrant/SQL, fetch full live parent records
    from DuckDB (prices, 30-day history, ratings, pros/cons, compatibility, summary).
    """
    unique_refs = list(dict.fromkeys(r for r in product_refs if r))
    if not unique_refs:
        return []

    quoted_refs = ", ".join("'" + r.replace("'", "''") + "'" for r in unique_refs[:20])
    sql = f"""
        SELECT
            e.product_ref,
            e.category,
            e.name_clean,
            e.brand,
            e.product_type,
            e.use_cases_json,
            e.compatibility_tags_json,
            e.short_description,
            c.price_eur,
            c.user_rating,
            c.user_review_count,
            c.test_grade,
            c.has_expert_review,
            c.total_offer_count,
            c.pros_clean,
            c.cons_clean,
            ph.min_price_30d_eur,
            ph.avg_price_30d_eur,
            ph.price_change_pct
        FROM products_enriched e
        INNER JOIN products_cleaned c ON e.product_ref = c.product_ref
        LEFT JOIN price_history ph ON e.product_ref = ph.product_ref
        WHERE e.product_ref IN ({quoted_refs})
        LIMIT 20
    """
    res = run_readonly_sql(sql)
    if not res["ok"]:
        log.error("Parent hydration SQL failed: %s", res.get("error"))
        return []

    scores = scores_by_ref or {}
    parent_by_ref = {row["product_ref"]: row for row in res.get("rows", [])}

    hydrated: list[dict[str, Any]] = []
    for ref in unique_refs:
        row = parent_by_ref.get(ref)
        if not row or row.get("price_eur") is None:
            continue
        hydrated.append(
            {
                "product_ref": ref,
                "category": row.get("category", ""),
                "name_clean": row.get("name_clean", ""),
                "brand": row.get("brand", ""),
                "product_type": row.get("product_type", ""),
                "price_eur": float(row["price_eur"]),
                "min_price_30d_eur": row.get("min_price_30d_eur"),
                "avg_price_30d_eur": row.get("avg_price_30d_eur"),
                "price_change_pct": row.get("price_change_pct"),
                "user_rating": row.get("user_rating"),
                "user_review_count": row.get("user_review_count"),
                "test_grade": row.get("test_grade"),
                "has_expert_review": bool(row.get("has_expert_review")),
                "total_offer_count": row.get("total_offer_count"),
                "compatibility_tags_json": row.get("compatibility_tags_json"),
                "use_cases_json": row.get("use_cases_json"),
                "pros_clean": (row.get("pros_clean") or "")[:300],
                "cons_clean": (row.get("cons_clean") or "")[:300],
                "short_description": row.get("short_description") or "",
                "score": float(scores.get(ref, 0.0)),
            }
        )
    return hydrated

@traceable(name="fetch_complementary_items", run_type="retriever")
def _fetch_complementary_items(
    category: str | None,
    preferred_brands: list[str] | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """
    Fetch and hydrate complementary catalog items (e.g., lenses/SD cards for cameras)
    when the user asks for a kit plan before adding items to active_kit.
    """
    if not category or category not in COMPLEMENTARY_TYPES:
        return []

    comp_types = COMPLEMENTARY_TYPES[category]
    quoted_types = ", ".join(f"'{t}'" for t in comp_types)
    safe_cat = category.replace("'", "''")

    brand_order = ""
    if preferred_brands:
        quoted_brands = ", ".join(
            "'" + b.strip().lower().replace("'", "''") + "'"
            for b in preferred_brands
            if b.strip()
        )
        if quoted_brands:
            brand_order = f"CASE WHEN LOWER(e.brand) IN ({quoted_brands}) THEN 0 ELSE 1 END, "

    sql = f"""
        SELECT e.product_ref
        FROM products_enriched e
        INNER JOIN products_cleaned c ON e.product_ref = c.product_ref
        WHERE e.category = '{safe_cat}'
          AND e.product_type IN ({quoted_types})
          AND c.price_eur IS NOT NULL
        ORDER BY {brand_order} c.price_eur ASC
        LIMIT {min(limit, 20)}
    """
    res = run_readonly_sql(sql)
    if not res["ok"] or not res.get("rows"):
        return []

    refs = [r["product_ref"] for r in res["rows"] if r.get("product_ref")]
    return _hydrate_parent_records(refs)

@traceable(name="idealo_advisor_turn", run_type="chain")
def handle_turn(user_message: str, state: SessionState) -> str:
    # 1. Route & update SessionState

    gate = evaluate_user_input(user_message)
    if not gate.allowed:
        log.warning("Input blocked | category=%s | events=%s", gate.category, gate.events)
        return gate.refusal_message or "I cannot process that request."

    clean_message = gate.sanitized_text

    # 2. Route the cleaned message
    decision = route_user_message(clean_message, state)
    log.info(
        "Router decision: intent=%s | category=%s | budget=%s",
        decision.intent,
        decision.category,
        decision.budget_eur,
    )

    state.update_constraints(
        category=decision.category,
        budget_eur=decision.budget_eur,
        clear_budget=decision.clear_budget,
        monthly_savings_eur=decision.monthly_savings_eur,
        use_case=decision.use_case,
        preferred_brands=decision.preferred_brands,
        owned_gear=decision.owned_gear,
    )

    ranked_candidates: list[dict[str, Any]] = []
    kit_plan = None
    retrieval_note: str | None = None

    # 2. Retrieval pipeline for product search
    if decision.intent == "search_products":
        budget_window = calculate_budget_buffer(state.budget_eur) if state.budget_eur else None
        sql_plan = generate_sql_query(user_message, state, budget_window)
        log.info("Generated SQL: %s", sql_plan.sql)

        sql_res = run_readonly_sql(sql_plan.sql)
        sql_rows = sql_res["rows"] if sql_res["ok"] else []
        search_query = decision.search_query_rewrite or state.use_case or user_message

        candidate_refs: list[str] = []
        scores_by_ref: dict[str, float] = {}

        if sql_rows:
            allowed_refs = [r["product_ref"] for r in sql_rows if r.get("product_ref")]
            vec_res = run_readonly_vector_search(
                query_text=search_query,
                allowed_product_refs=allowed_refs,
                top_k=20,
            )
            if vec_res["ok"] and vec_res["results"]:
                for hit in vec_res["results"]:
                    ref = hit.get("product_ref")
                    if ref:
                        candidate_refs.append(ref)
                        scores_by_ref[ref] = float(hit.get("score", 0.0))
            else:
                candidate_refs = allowed_refs
        else:
            # Fallback mode: semantic search over category when SQL returns 0 rows
            retrieval_note = (
                "No exact SQL matches were found within the strict filter/budget. "
                "Showing closest semantic matches from the catalog with live DB prices."
            )
            vec_res = run_readonly_vector_search(
                query_text=search_query,
                allowed_product_refs=None,
                category=state.category,
                top_k=10,
            )
            if vec_res["ok"] and vec_res["results"]:
                for hit in vec_res["results"]:
                    ref = hit.get("product_ref")
                    if ref:
                        candidate_refs.append(ref)
                        scores_by_ref[ref] = float(hit.get("score", 0.0))

        # Hydrate full parent records from DuckDB for every path
        hydrated_parents = _hydrate_parent_records(candidate_refs, scores_by_ref)
        ranked_candidates = rank_candidates_by_budget_and_relevance(
            hydrated_parents, budget_eur=state.budget_eur, top_n=8
        )

        # Save Top 5 to SessionState.shortlist
        state.shortlist = [
            ProductCandidate(
                product_ref=c["product_ref"],
                name_clean=c.get("name_clean", ""),
                brand=c.get("brand", ""),
                category=c.get("category", state.category or ""),
                product_type=c.get("product_type", ""),
                price_eur=float(c.get("price_eur", 0.0)),
                score=float(c.get("score", 0.0)),
                budget_status=c.get("budget_status", "in_budget"),
                dip_signal=c.get("dip_signal", "neutral"),
                min_price_30d_eur=c.get("min_price_30d_eur"),
                short_description=c.get("short_description", ""),
            )
            for c in ranked_candidates[:5]
            if c.get("product_ref")
        ]

    # 3. Deterministic kit financial planner + automatic complementary hydration
    elif decision.intent == "plan_kit":
        state.mode = "kit_planning"
        if state.active_kit:
            kit_plan = build_staged_kit_plan(
                items=state.active_kit,
                starting_budget_eur=state.budget_eur or 0.0,
                monthly_savings_eur=state.monthly_savings_eur or 0.0,
            )
        else:
            complementary = _fetch_complementary_items(
                category=state.category,
                preferred_brands=state.preferred_brands,
            )
            if complementary:
                ranked_candidates = rank_candidates_by_budget_and_relevance(
                    complementary, budget_eur=state.budget_eur, top_n=8
                )
                retrieval_note = (
                    "The user asked for a complete kit plan while active_kit is empty. "
                    "Pair the primary items in current_shortlist with these live-priced "
                    "complementary catalog items to calculate exact kit totals. Do not estimate prices."
                )

    elif decision.intent == "setup_advice":
        state.mode = "post_purchase_setup"

    # 4. Generate Advisor reply & record history
    reply = generate_advisor_reply(
        user_message=user_message,
        state=state,
        ranked_candidates=ranked_candidates or None,
        kit_plan=kit_plan,
        retrieval_note=retrieval_note,
    )
    state.add_turn("user", user_message)
    state.add_turn("assistant", reply)
    return reply


if __name__ == "__main__":
    session = SessionState()
    print("Idealo Kit Advisor CLI (type 'exit' to quit)\n")
    while True:
        user_in = input("You: ").strip()
        if not user_in or user_in.lower() in {"exit", "quit"}:
            break
        answer = handle_turn(user_in, session)
        print(f"\nAdvisor:\n{answer}\n" + "-" * 60 + "\n")