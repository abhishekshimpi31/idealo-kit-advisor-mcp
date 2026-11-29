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
  - *Execution Sandboxes:* Read-only DuckDB connections with `sqlglot` AST validation and row/timeout caps.
  - *Post-Router & Post-Advisor Checks:* Prevents phantom budget drift, forces DB lookups for unseen models, and verifies every `€` price in the final reply against hydrated catalog records.
- **Full Observability & Evaluation:**
  - **LangSmith:** Centralized `wrap_openai` client tracing + `@traceable` spans across the entire turn waterfall.
  - **Ragas v0.4:** Reference-free `Faithfulness` and `ContextUtilization` scoring over structured JSONL turn traces.
  - **Automated Golden Set:** End-to-end regression suite (`tests/eval_golden_set.py`).

---

## System Architecture & Pipeline Flow

### 1. Offline Data & Indexing Pipeline

```mermaid
flowchart LR
    A[idealo MCP Server<br/>OAuth 2.0 / HTTP] --> B[data_extraction/<br/>mcp_client.py]
    B --> C[(DuckDB<br/>products_cleaned &<br/>price_history)]
    C --> D[Structured LLM<br/>Enrichment]
    D --> E[(DuckDB<br/>products_enriched)]
    D --> F[semantic_model.json<br/>~400-token Schema]
    E --> G[(Local Qdrant<br/>Dense bge-m3 +<br/>Sparse BM25)]

flowchart TD
    U[User Message via Gradio UI] --> G1{Stage 1 & 2 Input Gatekeeper<br/>PII Redact / Injection / Scope}
    G1 -- Blocked --> R0[Polite Refusal + Trace Log]
    G1 -- Allowed --> RT[Router Agent<br/>Intent + Constraints + History]
    RT --> G2[Post-Router Guardrails<br/>No Phantom Budget / Unseen Model Check]
    G2 --> SS[(SessionState<br/>Reset on Category Switch)]

    SS --> INT{Intent Branch}

    INT -- search_products --> SQL[SQL Agent<br/>+ semantic_model.json]
    SQL --> SB1[DuckDB Read-Only Sandbox<br/>sqlglot AST + Row Cap]
    SB1 --> QD[Qdrant Hybrid Rerank<br/>bge-m3 + BM25]
    QD --> HYD[DuckDB Parent-Child Hydration<br/>Exact Prices & 30d Lows]
    HYD --> FIN1[Budget Buffer & Dip Signals]

    INT -- plan_kit --> KP{active_kit empty?}
    KP -- Yes --> COMP[Auto-Fetch & Hydrate<br/>Complementary Items]
    KP -- No --> FIN2[Staged Monthly Kit Planner]

    INT -- compare_shortlist /<br/>setup_advice / chitchat --> ADV

    FIN1 --> ADV[Advisor Agent<br/>Grounded Reply Generation]
    COMP --> ADV
    FIN2 --> ADV

    ADV --> G3[Post-Advisor Guardrail<br/>EUR Price Grounding Audit]
    G3 --> OUT[Gradio Response]
    G3 -.-> OBS[LangSmith Waterfall +<br/>logs/traces.jsonl -> Ragas v0.4]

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


pip install -r requirements.txt


LLM_API_KEY=your_gemini_or_openai_compatible_key
LLM_BASE_URL=[https://generativelanguage.googleapis.com/v1beta/openai/](https://generativelanguage.googleapis.com/v1beta/openai/)
LLM_FAST_MODEL=gemini-2.5-flash
LLM_SMART_MODEL=gemini-2.5-flash

# LangSmith Observability
LANGSMITH_TRACING=true
LANGSMITH_ENDPOINT=[https://api.smith.langchain.com](https://api.smith.langchain.com)
LANGSMITH_API_KEY=lsv2_pt_your_key_here
LANGSMITH_PROJECT=idealo-kit-advisor-mcp



python app.py



# Verify 2-stage input guardrails
python -m tests.test_input_guardrails

# Run automated Golden Set regression tests
python -m tests.eval_golden_set

# Score live chat traces with Ragas v0.4 (Faithfulness & ContextUtilization)
python -m observability.ragas_eval --limit 10