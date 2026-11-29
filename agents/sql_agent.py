from pydantic import BaseModel, Field

import config
from agents.llm_client import get_llm_client, llm_retry
from agents.session_state import SessionState
from database.generate_semantic_model import load_semantic_model_for_prompt
from finance.budget_buffer import BudgetWindow
from prompts.sql_agent_prompt import get_sql_agent_system_prompt


class SQLPlan(BaseModel):
    sql: str = Field(..., description="Single valid, read-only DuckDB SELECT statement.")
    reasoning: str = Field(..., description="Brief 1-sentence explanation of the filter choices.")


@llm_retry
def generate_sql_query(
    user_message: str,
    state: SessionState,
    budget_window: BudgetWindow | None = None,
) -> SQLPlan:
    client = get_llm_client()
    semantic_schema = load_semantic_model_for_prompt(category=state.category)

    system_prompt = get_sql_agent_system_prompt(semantic_schema_json=semantic_schema)

    # system_prompt = (
    #     "You are a strict DuckDB SQL generator for a German (DE) product catalog.\n"
    #     "Follow the schema, valid enum values, and rules below verbatim.\n"
    #     "Always LEFT JOIN price_history ph ON e.product_ref = ph.product_ref and select "
    #     "`ph.min_price_30d_eur` so downstream financial logic can detect 30-day dips.\n\n"
    #     f"{semantic_schema}"
    # )

    budget_note = (
        f"Target budget: €{budget_window.budget_eur:,.2f} | "
        f"Max SQL search cap (with dynamic buffer): €{budget_window.max_search_price_eur:,.2f}"
        if budget_window
        else "No budget cap specified."
    )

    user_content = (
        f"SESSION STATE:\n{state.to_prompt_context()}\n"
        f"BUDGET WINDOW: {budget_note}\n"
        f"USER REQUEST: {user_message}"
    )

    completion = client.beta.chat.completions.parse(
        model=config.LLM_FAST_MODEL,
        temperature=0.0,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        response_format=SQLPlan,
    )
    parsed = completion.choices[0].message.parsed
    if parsed is None:
        raise ValueError("SQL Agent returned empty output.")
    return parsed