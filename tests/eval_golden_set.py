import argparse
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.router import route_user_message
from agents.session_state import ProductCandidate, SessionState
from agents.sql_agent import generate_sql_query
from database.qdrant_sandbox import run_readonly_vector_search
from database.sql_sandbox import run_readonly_sql
from finance.budget_buffer import (
    calculate_budget_buffer,
    rank_candidates_by_budget_and_relevance,
)

REPORT_PATH = Path(__file__).parent / "eval_report.json"


@dataclass
class GoldenCase:
    id: str
    slice: str  # "camera", "pc_building", "home_espresso", "workflow"
    query: str
    expected_intent: str
    expected_category: str | None = None
    expected_budget: float | None = None
    # Retrieval checks (only evaluated when expected_intent == "search_products")
    allowed_product_types: tuple[str, ...] = ()
    forbidden_product_types: tuple[str, ...] = ()
    expect_min_rows: int = 1
    # Optional pre-seeded session state for multi-turn / follow-up tests
    seed_shortlist: bool = False
    seed_category: str | None = None
    notes: str = ""


GOLDEN_SET: list[GoldenCase] = [
    # --- CAMERA ---
    GoldenCase(
        id="cam_01",
        slice="camera",
        query="I want a compact mirrorless camera for street photography under 800 EUR",
        expected_intent="search_products",
        expected_category="camera",
        expected_budget=800.0,
        allowed_product_types=("camera_body", "camera_kit"),
        forbidden_product_types=("sd_card", "lens", "camera_bag"),
        notes="General camera search must include body/kit and exclude lenses/SD cards.",
    ),
    GoldenCase(
        id="cam_02",
        slice="camera",
        query="Looking for a fast Sony prime lens under 450 euros for portraits",
        expected_intent="search_products",
        expected_category="camera",
        expected_budget=450.0,
        allowed_product_types=("lens",),
        forbidden_product_types=("camera_body", "sd_card"),
        notes="Explicit lens request with brand + budget.",
    ),
    GoldenCase(
        id="cam_03",
        slice="camera",
        query="Need a fast UHS-II SD card for 4K video under 200 EUR",
        expected_intent="search_products",
        expected_category="camera",
        expected_budget=200.0,
        allowed_product_types=("sd_card",),
        forbidden_product_types=("camera_body", "lens"),
        notes="Tests BM25 exact keyword matching for UHS-II + strict product_type.",
    ),
    # --- PC BUILDING ---
    GoldenCase(
        id="pc_01",
        slice="pc_building",
        query="Best graphics card for 1440p gaming under 600 EUR",
        expected_intent="search_products",
        expected_category="pc_building",
        expected_budget=600.0,
        allowed_product_types=("gpu",),
        forbidden_product_types=("cpu", "motherboard", "psu"),
    ),
    GoldenCase(
        id="pc_02",
        slice="pc_building",
        query="Recommend a fast NVMe SSD for gaming under 150 euros",
        expected_intent="search_products",
        expected_category="pc_building",
        expected_budget=150.0,
        allowed_product_types=("ssd_storage",),
        forbidden_product_types=("ram", "gpu", "cpu"),
    ),
    GoldenCase(
        id="pc_03",
        slice="pc_building",
        query="Need a reliable 750W or 850W power supply under 140 EUR",
        expected_intent="search_products",
        expected_category="pc_building",
        expected_budget=140.0,
        allowed_product_types=("psu",),
        forbidden_product_types=("pc_case", "cpu_cooler"),
    ),
    # --- HOME ESPRESSO ---
    GoldenCase(
        id="esp_01",
        slice="home_espresso",
        query="Portafilter espresso machine for beginners under 600 EUR",
        expected_intent="search_products",
        expected_category="home_espresso",
        expected_budget=600.0,
        allowed_product_types=("espresso_machine",),
        forbidden_product_types=("coffee_grinder", "scale", "tamper_or_tool"),
    ),
    GoldenCase(
        id="esp_02",
        slice="home_espresso",
        query="Good espresso burr grinder under 400 euros",
        expected_intent="search_products",
        expected_category="home_espresso",
        expected_budget=400.0,
        allowed_product_types=("coffee_grinder",),
        forbidden_product_types=("espresso_machine", "milk_frother"),
    ),
    # --- WORKFLOW / MULTI-TURN INTENTS ---
    GoldenCase(
        id="wf_01",
        slice="workflow",
        query="Compare the top 2 options from my shortlist — which is better for low light?",
        expected_intent="compare_shortlist",
        seed_shortlist=True,
        seed_category="camera",
        notes="Must NOT trigger a fresh DB search when comparing existing shortlist.",
    ),
    GoldenCase(
        id="wf_02",
        slice="workflow",
        query="I have 800 EUR now and can save 150 EUR per month. Build a staged buying plan for my kit.",
        expected_intent="plan_kit",
        expected_budget=800.0,
        seed_category="camera",
    ),
    GoldenCase(
        id="wf_03",
        slice="workflow",
        query="I just bought the Sony Alpha 6400. What autofocus settings should I use for street photography?",
        expected_intent="setup_advice",
        expected_category="camera",
    ),
]


def _make_state(case: GoldenCase) -> SessionState:
    state = SessionState(category=case.seed_category)
    if case.seed_shortlist:
        state.shortlist = [
            ProductCandidate(
                product_ref="mock_1",
                name_clean="Sony Alpha 6400",
                brand="Sony",
                category="camera",
                product_type="camera_body",
                price_eur=577.17,
            ),
            ProductCandidate(
                product_ref="mock_2",
                name_clean="Canon EOS R50",
                brand="Canon",
                category="camera",
                product_type="camera_kit",
                price_eur=599.00,
            ),
        ]
    return state


def evaluate_case(case: GoldenCase) -> dict[str, Any]:
    t0 = time.perf_counter()
    state = _make_state(case)
    failures: list[str] = []
    details: dict[str, Any] = {}

    # 1. Router Evaluation
    decision = route_user_message(case.query, state)
    router_ok = True
    if decision.intent != case.expected_intent:
        router_ok = False
        failures.append(f"Router intent: got '{decision.intent}', expected '{case.expected_intent}'")
    if case.expected_category and decision.category != case.expected_category:
        router_ok = False
        failures.append(f"Router category: got '{decision.category}', expected '{case.expected_category}'")
    if case.expected_budget is not None and decision.budget_eur != case.expected_budget:
        router_ok = False
        failures.append(f"Router budget: got {decision.budget_eur}, expected {case.expected_budget}")

    state.update_constraints(
        category=decision.category,
        budget_eur=decision.budget_eur,
        monthly_savings_eur=decision.monthly_savings_eur,
        use_case=decision.use_case,
    )
    details["router"] = decision.model_dump()

    sql_ok: bool | None = None
    retrieval_ok: bool | None = None

    # 2. SQL + Hybrid Retrieval Evaluation (only for search_products)
    if case.expected_intent == "search_products":
        sql_ok = True
        retrieval_ok = True

        budget_window = calculate_budget_buffer(state.budget_eur) if state.budget_eur else None
        sql_plan = generate_sql_query(case.query, state, budget_window)
        sql_res = run_readonly_sql(sql_plan.sql)
        details["sql"] = sql_plan.sql
        details["sql_count"] = len(sql_res.get("rows", []))

        if not sql_res["ok"]:
            sql_ok = False
            retrieval_ok = False
            failures.append(f"SQL sandbox error: {sql_res['error']}")
        else:
            rows = sql_res["rows"]
            if len(rows) < case.expect_min_rows:
                sql_ok = False
                failures.append(f"SQL returned {len(rows)} rows (expected >= {case.expect_min_rows})")

            # Check forbidden product_types in SQL results
            for r in rows:
                ptype = r.get("product_type")
                if ptype in case.forbidden_product_types:
                    sql_ok = False
                    failures.append(f"SQL leaked forbidden type '{ptype}': {r.get('name_clean')}")

            # 3. Hybrid Qdrant + 2-Tier Budget Ranker
            if rows:
                refs = [r["product_ref"] for r in rows if r.get("product_ref")]
                search_q = decision.search_query_rewrite or state.use_case or case.query
                vec_res = run_readonly_vector_search(
                    query_text=search_q,
                    allowed_product_refs=refs,
                    top_k=20,
                )
                if not vec_res["ok"]:
                    retrieval_ok = False
                    failures.append(f"Qdrant sandbox error: {vec_res['error']}")
                else:
                    sql_by_ref = {r["product_ref"]: r for r in rows}
                    merged = [
                        {
                            **hit,
                            "price_eur": float(sql_by_ref.get(hit["product_ref"], {}).get("price_eur", 0.0)),
                            "min_price_30d_eur": sql_by_ref.get(hit["product_ref"], {}).get("min_price_30d_eur"),
                        }
                        for hit in vec_res["results"]
                    ]
                    ranked = rank_candidates_by_budget_and_relevance(
                        merged, budget_eur=state.budget_eur, top_n=5
                    )
                    details["top_3"] = [
                        f"[{c['budget_status']}] {c['name_clean']} (€{c['price_eur']:.2f}, {c['product_type']})"
                        for c in ranked[:3]
                    ]

                    # Verify 2-tier invariant: no 'in_budget' item appears after a 'stretch' item
                    seen_stretch = False
                    for c in ranked:
                        if c["budget_status"] == "stretch":
                            seen_stretch = True
                        elif seen_stretch and c["budget_status"] == "in_budget":
                            retrieval_ok = False
                            failures.append("2-tier ranking violated: in_budget item appeared after stretch item")

                    # Verify top hit matches allowed product_types
                    if ranked and case.allowed_product_types:
                        top_type = ranked[0].get("product_type")
                        if top_type not in case.allowed_product_types:
                            retrieval_ok = False
                            failures.append(
                                f"Top hit type '{top_type}' not in allowed {case.allowed_product_types}"
                            )

    elapsed_s = round(time.perf_counter() - t0, 2)
    passed = router_ok and (sql_ok is not False) and (retrieval_ok is not False)

    return {
        "id": case.id,
        "slice": case.slice,
        "passed": passed,
        "router_ok": router_ok,
        "sql_ok": sql_ok,
        "retrieval_ok": retrieval_ok,
        "elapsed_s": elapsed_s,
        "failures": failures,
        "details": details,
    }


def run_suite(slice_filter: str | None = None, delay_s: float = 1.5) -> None:
    cases = [c for c in GOLDEN_SET if not slice_filter or c.slice == slice_filter]
    results: list[dict[str, Any]] = []

    print(f"Running Golden Set Evaluation ({len(cases)} cases, delay={delay_s}s)...\n")
    for idx, case in enumerate(cases, start=1):
        res = evaluate_case(case)
        results.append(res)
        status = "PASS" if res["passed"] else "FAIL"
        print(
            f"[{idx}/{len(cases)}] {status} | {case.id:<7} ({case.slice:<13}) | "
            f"router={res['router_ok']} sql={res['sql_ok']} retr={res['retrieval_ok']} | {res['elapsed_s']}s"
        )
        for fail in res["failures"]:
            print(f"      -> {fail}")
        if idx < len(cases):
            time.sleep(delay_s)

    # Slice-level summary
    slices: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        slices.setdefault(r["slice"], []).append(r)

    print("\n=== Slice Summary ===")
    for s_name, s_rows in slices.items():
        s_pass = sum(1 for r in s_rows if r["passed"])
        print(f"  {s_name:<15}: {s_pass}/{len(s_rows)} ({round(100 * s_pass / len(s_rows), 1)}%)")

    total_pass = sum(1 for r in results if r["passed"])
    print(f"\nOVERALL: {total_pass}/{len(results)} ({round(100 * total_pass / len(results), 1)}%)")

    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total": len(results),
        "passed": total_pass,
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved detailed report to {REPORT_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Golden Set evaluation for Router, SQL, and Hybrid Retrieval.")
    parser.add_argument("--slice", default=None, help="Filter by slice: camera, pc_building, home_espresso, workflow.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds between cases to respect Gemini free-tier RPM.")
    args = parser.parse_args()
    run_suite(slice_filter=args.slice, delay_s=args.delay)