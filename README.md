# idealo Kit Advisor (MCP Multi-Agent System)

A production-grade AI shopping, kit-planning, and post-purchase setup advisor for the German (`DE`) market, powered by the official **idealo MCP server**, **DuckDB**, **Qdrant Hybrid Search**, and a guarded multi-agent pipeline.

Instead of acting as a basic single-item search wrapper, this system builds compatibility-aware gear kits across complex hobbies (**Photography**, **PC Building**, and **Home Espresso**), surfaces **"Buy Now vs. Wait for Price Dip"** signals from 30-day price history, plans staged monthly budgets, and enforces strict price grounding to eliminate hallucinations.

---

## Key Features

- **Live idealo MCP Ingestion & Enrichment:** Connects to `https://mcp.idealo.com/mcp` via Streamable HTTP + OAuth 2.0 (with local token persistence) to ingest catalog data, shop offers, and 30-day price history into DuckDB, then enriches items with strict category allowlists, use cases, and compatibility tags.
- **Hybrid Retrieval + Parent-Child Hydration:** Combines read-only DuckDB SQL filtering with local persistent **Qdrant** hybrid search (Dense `bge-m3` + Sparse `BM25`), then hydrates full live parent records from DuckDB (`_hydrate_parent_records`) so every price and 30-day low is 100% exact.
- **Multi-Agent Orchestration & Stateful Memory:** Coordinates a `Router`, `SQL Agent`, `Advisor`, and deterministic `Financial Engine` over a `SessionState` that tracks constraints, resolves conversational follow-ups, resets stale budgets on category switches, and supports explicit budget clearing.
- **Dynamic Budget Buffer & Staged Kit Planning:** Automatically applies a transparent budget buffer (`[IN BUDGET]` vs. `[STRETCH]`), computes `buy_now` / `wait_for_dip` signals, auto-hydrates complementary items (e.g., lenses for cameras, grinders for espresso machines), and builds month-by-month buying plans.
- **End-to-End Guardrails (OWASP LLM-Aligned):**
  - *Pre-Retrieval Gate:* 2-stage deterministic + semantic LLM gatekeeper (length cap, invisible Unicode stripping, GDPR PII redaction for DE IBAN/email/phone, prompt/SQL injection blocking, and domain scope checks).
  - *Execution Sandboxes:* Isolated read-only DuckDB and Qdrant sandboxes (detailed below).
  - *Post-Router & Post-Advisor Checks:* Prevents phantom budget drift, forces DB lookups for unseen models, and verifies every `€` price in the final reply against hydrated catalog records.
- **Full Observability & Evaluation:**
  - **LangSmith:** Centralized `wrap_openai` client tracing + `@traceable` spans across the entire turn waterfall.
  - **Ragas v0.4:** Reference-free `Faithfulness` and `ContextUtilization` scoring over structured JSONL turn traces.
  - **Automated Golden Set:** End-to-end regression suite (`tests/eval_golden_set.py`).

---

## System Architecture & Pipeline Flow

                    ┌──────────────────────────────────────────────┐
                    │       idealo MCP Server (OAuth 2.0 / HTTP)   │
                    └──────────────────────┬───────────────────────┘
                                           │
                      [data_extraction/mcp_client.py Ingestion]
                                           │
                                           ▼
                    ┌──────────────────────────────────────────────┐
                    │   DuckDB (products_cleaned & price_history)  │
                    └──────────────────────┬───────────────────────┘
                                           │
                      [Structured LLM Enrichment (Category Rules)]
                      (product_type, use_cases, compatibility_tags)
                                           │
                 ┌─────────────────────────┴─────────────────────────┐
                 ▼                                                   ▼
     [Qdrant Hybrid Vector Store]                      [DuckDB Parent Store & Schema]
     (Dense bge-m3 + Sparse BM25)                      (products_enriched + semantic_model)
                 │                                                   │
                 │                                                   │
    ═════════════╪═════════════ ONLINE TURN PIPELINE ════════════════╪═════════════
                 │                                                   │
                 │      ┌────────────────────────────────────────┐   │
                 │      │       User Query (Gradio Web UI)       │   │
                 │      └───────────────────┬────────────────────┘   │
                 │                          ▼                        │
                 │       [Stage 1 & 2 Input Guardrail Gatekeeper]    │
                 │       (PII Redaction, Injection & Scope Check)    │
                 │                          │                        │
                 │                          ▼                        │
                 │       [Router Agent + Post-Router Guardrails]     │
                 │       (Intent, Chat History, Budget Safeguards)   │
                 │                          │                        │
                 │                          ▼                        │
                 │       [SessionState Update & Category Reset]      │
                 │                          │                        │
                 │        ┌─────────────────┴──────────────────┐     │
                 │        ▼ (search_products)       (plan_kit) ▼     │
                 │  [SQL Agent + DuckDB Sandbox]     [Auto-Fetch     │
                 │  (sqlglot AST + Row/Time Cap)      Complementary  │
                 │        │                           Items or       │
                 │        ▼                           Kit Planner]   │
                 │  [Allowed product_refs]                     │     │
                 │        │                                    │     │
                 ▼◄───────┘                                    │     │
     [Top-K Child Candidates]                                  │     │
                 │                                             │     │
                 ▼                                             ▼     ▼
     [Deduplicated Parent Lookup] ───────────────────► [DuckDB Parent Hydration]
                                                       (Exact EUR Prices & 30d Lows)
                                                                     │
                                                                     ▼
                                                       [Budget Buffer & Dip Signals]
                                                       ([IN BUDGET]/[STRETCH], buy_now)
                                                                     │
                                                                     ▼
                                                       [Advisor Agent Synthesis]
                                                       (Grounded Prompts, Zero Guessing)
                                                                     │
                                                                     ▼
                                                       [Output Price Grounding Audit]
                                                       (Verify Every € Against DuckDB)
                                                                     │
                                            ┌────────────────────────┴────────────────────────┐
                                            ▼                                                 ▼
                                 [Gradio Chat Response]                          [Observability & Eval]
                                                                                 (LangSmith + Ragas v0.4)



## Folder Structure

```text

idealo-kit-advisor-mcp/
├── app.py                        # Gradio web chat interface
├── config.py                     # Centralized env vars, model names, paths, and constants
├── logger.py                     # Shared console + file logging
├── .env                          # Local API keys & LangSmith config (not committed)
├── data_extraction/
│   ├── mcp_client.py             # idealo MCP + OAuth 2.0 client
│   └── main.py                   # Batch category ingestion runner
├── database/
│   ├── db.py                     # DuckDB connection & persistence helpers
│   ├── sql_sandbox.py            # Read-only DuckDB sandbox with sqlglot AST validation
│   ├── qdrant_sandbox.py         # Local persistent Qdrant hybrid search (bge-m3 + BM25)
│   ├── semantic_model.json       # Compact category-scoped schema for the SQL Agent
│   └── idealo_data.duckdb        # Local DuckDB database (generated at runtime)
├── prompts/                      # Modular system prompts (DRY, one file per role)
│   ├── __init__.py
│   ├── enrichment_prompts.py     # Category allowlists & catalog enrichment rules
│   ├── guardrail_prompt.py       # Semantic input gatekeeper prompt
│   ├── router_prompt.py          # Intent & budget-preservation routing rules
│   ├── sql_agent_prompt.py       # Read-only DuckDB SQL generation rules
│   └── advisor_prompt.py         # Grounded advisory, kit-pairing & setup rules
├── agents/
│   ├── llm_client.py             # Single shared sync/async OpenAI client wrapped for LangSmith
│   ├── guardrails.py             # Input, Router, SQL, and Output Price Grounding guardrails
│   ├── session_state.py          # Multi-turn state, shortlist, active_kit & category reset
│   ├── router.py                 # Structured intent & constraint router
│   ├── sql_agent.py              # Schema-aware DuckDB query generator
│   ├── advisor.py                # Grounded response generator
│   └── orchestrator.py           # End-to-end turn pipeline & parent-child hydration
├── finance/
│   ├── budget_buffer.py          # Dynamic [IN BUDGET]/[STRETCH] & 30-day dip signals
│   └── kit_planner.py            # Deterministic staged monthly savings & kit planner
├── observability/
│   ├── tracer.py                 # Structured JSONL turn logger for Ragas
│   └── ragas_eval.py             # Ragas v0.4 reference-free Faithfulness & ContextUtilization
└── tests/
    ├── eval_golden_set.py        # Automated multi-turn regression suite
    └── test_input_guardrails.py  # Input gatekeeper unit tests

```