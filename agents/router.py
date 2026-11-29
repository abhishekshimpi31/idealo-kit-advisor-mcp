from typing import Literal
from pydantic import BaseModel, Field

import config
from agents.llm_client import get_llm_client, llm_retry
from agents.session_state import SessionState
from prompts.router_prompt import get_router_system_prompt

# ROUTER_SYSTEM_PROMPT = """You are the intent router for a German (DE) AI shopping and kit advisor.
# Analyze the user's latest message alongside the current session state and return structured routing instructions.

# INTENTS:
# - `search_products`: User wants to find, browse, or get recommendations for products (new search or refined constraints).
# - `compare_shortlist`: User asks follow-up questions about products already in `current_shortlist` (no new DB search needed).
# - `plan_kit`: User wants a multi-item kit or a staged monthly savings/buying plan.
# - `setup_advice`: User asks how to set up, dial in, or use gear they own or just bought.
# - `chitchat`: Greetings, clarifications, or off-topic remarks.

# CATEGORIES (only these 3 exist): `camera`, `pc_building`, `home_espresso`.
# Leave any field as `null` if the user did not mention or change it in this turn.

# STRICT BUDGET RULE:
# - Set `budget_eur` ONLY if the user explicitly writes a new number in their latest message (e.g., "my budget is 1500", "raise it to 2000", "under 800 EUR").
# - If the user asks to "stretch my budget", "go higher", or "show more expensive options" WITHOUT stating a new number, you MUST return `budget_eur: null` so the existing session budget is preserved.
# - `compare_shortlist`: Use ONLY if every product the usser mentions is ALREADY listed in `current_shortlist`. If the user asks about a specific model NOT in `current_shortlist` (e.g., "what about the Alpha 4 IV?"), you MUST route to `search_products`.
# """

ROUTER_SYSTEM_PROMPT = get_router_system_prompt()


class RouterDecision(BaseModel):
    intent: Literal["search_products", "compare_shortlist", "plan_kit", "setup_advice", "chitchat"]
    category: Literal["camera", "pc_building", "home_espresso"] | None = None
    budget_eur: float | None = Field(default=None, description="Explicit budget in EUR if mentioned.")
    clear_budget: bool = Field(
        default=False,
        description="Set True ONLY if the user explicitly says budget is not a constraint / no budget limit.",
    )
    monthly_savings_eur: float | None = Field(default=None)
    use_case: str | None = Field(default=None)
    preferred_brands: list[str] | None = None
    owned_gear: list[str] | None = None
    search_query_rewrite: str | None = Field(
        default=None,
        description="Clean technical search query resolving pronouns like 'both' using recent chat history.",
    )


@llm_retry
def route_user_message(user_message: str, state: SessionState) -> RouterDecision:
    client = get_llm_client()
    
    recent_history = "\n".join(
        f"{m.role.upper()}: {m.content[:400]}"
        for m in state.history[-4:]
    ) or "None"

    user_content = (
        f"CURRENT SESSION STATE:\n{state.to_prompt_context()}\n\n"
        f"RECENT CONVERSATION:\n{recent_history}\n\n"
        f"USER MESSAGE:\n{user_message}"
    )

    completion = client.beta.chat.completions.parse(
        model=config.LLM_FAST_MODEL,
        temperature=0.0,
        messages=[
            {"role": "system", "content": get_router_system_prompt()},
            {"role": "user", "content": user_content},
        ],
        response_format=RouterDecision,
    )
    return completion.choices[0].message.parsed or RouterDecision(intent="chitchat")