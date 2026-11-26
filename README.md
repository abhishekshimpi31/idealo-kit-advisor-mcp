# idealo Kit Advisor (MCP Agent)

An AI shopping and setup assistant powered by the official **idealo MCP server**. Instead of acting as a basic single-item search wrapper, this agent builds budget-constrained gear kits across compatibility-heavy hobbies (**Photography**, **PC Building**, and **Home Espresso**), compares **"Buy Now vs. Wait for Price Dip"** strategies using 30-day price history, and assists with post-purchase setup and return policies.

---

## Key Features

* **Live idealo MCP Integration:** Connects directly to `https://mcp.idealo.com/mcp` via Streamable HTTP and OAuth 2.0 (with local token persistence) to pull live catalog data, shop offers, and 30-day price analytics.
* **Budget-Constrained Kit Building:** Recommends compatible multi-item setups (e.g., camera body + lens + SD card) tailored to the user's use case and strict budget.
* **"Buy Now vs. Wait & Upgrade" Strategy:** Uses a transparent 30-day price-dip heuristic to show what fits the budget today versus what higher-tier gear becomes affordable by waiting for a dip or stretching the budget by €200–€300.
* **Local DuckDB Data Layer:** Caches raw and parsed MCP payloads locally in DuckDB for fast querying, offline demo resilience, and easy migration to Snowflake.
* **Post-Purchase & Return Assistant *(Planned)*:** Guides users through initial gear setup and surfaces shop-specific return policies pulled from idealo offers.

---

## Project Structure

```text
idealo-kit-advisor-mcp/
├── config.py                  # Centralized environment variables, paths, and search queries
├── logger.py                  # Shared console + file logging setup
├── .env                       # Local environment overrides (not committed)
├── .gitignore                 # Excludes tokens, DuckDB files, logs, and venv
├── data_extraction/
│   ├── __init__.py
│   ├── mcp_client.py          # Reusable idealo MCP + OAuth 2.0 client
│   └── main.py                # Batch ingestion runner across categories
├── database/
│   ├── __init__.py
│   ├── db.py                  # DuckDB connection and persistence helpers
│   └── idealo_data.duckdb     # Local database file (generated at runtime)
├── logs/                      # Application logs (generated at runtime)
├── llm/                       # [Planned] Agent workflow, prompts, and budget math tools
├── ui/                        # [Planned] Gradio chat & comparison interface
└── evaluation/                # [Planned] Ragas evaluation and chatbot monitoring