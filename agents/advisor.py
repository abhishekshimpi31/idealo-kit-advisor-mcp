import json
from typing import Any

import config
from agents.llm_client import get_llm_client, llm_retry
from agents.session_state import SessionState
from finance.kit_planner import StagedKitPlan
from prompts.advisor_prompt import get_advisor_system_prompt

# ADVISOR_SYSTEM_PROMPT = """You are a sharp, honest German (DE) shopping and kit advisor.
# Your job is to recommend the best 3-5 products from the provided ranked candidates, explain real trade-offs, and guide budget/kit decisions.

# STRICT RULES:
# 1. GROUNDING ONLY: Mention ONLY products, prices, and specs present in the provided candidates or session state. Never invent prices or models.
# 2. BUDGET TRANSPARENCY: Clearly distinguish `[IN BUDGET]` picks from `[STRETCH]` picks. Always lead with in-budget options.
# 3. PRICE TIMING: If a product has `dip_signal == "buy_now"`, note that it is near its 30-day low. If `wait_for_dip`, mention its 30-day low price.
# 4. CONCISE & SCANNABLE: Use a short opening verdict, clean bullet points or a compact comparison table, and end with one natural next step (e.g., building a staged kit plan or narrowing by lens/mount).
# """

ADVISOR_SYSTEM_PROMPT = get_advisor_system_prompt()


@llm_retry
def generate_advisor_reply(
    user_message: str,
    state: SessionState,
    ranked_candidates: list[dict[str, Any]] | None = None,
    kit_plan: StagedKitPlan | None = None,
    retrieval_note: str | None = None,
) -> str:
    client = get_llm_client()

    context_blocks = [f"SESSION STATE:\n{state.to_prompt_context()}"]

    if retrieval_note:
        context_blocks.append(f"RETRIEVAL NOTE:\n{retrieval_note}")

    if ranked_candidates:
        context_blocks.append(
            "RANKED CANDIDATES (Top 8, already sorted In-Budget first, then Stretch):\n"
            + json.dumps(ranked_candidates, ensure_ascii=False, indent=2)
        )

    if kit_plan:
        context_blocks.append(
            "DETERMINISTIC STAGED KIT PLAN:\n" + kit_plan.model_dump_json(indent=2)
        )

    messages: list[dict[str, str]] = [{"role": "system", "content": ADVISOR_SYSTEM_PROMPT}]
    for turn in state.history[-6:]:
        messages.append({"role": turn.role, "content": turn.content})

    messages.append(
        {
            "role": "user",
            "content": f"{chr(10).join(context_blocks)}\n\nUSER MESSAGE:\n{user_message}",
        }
    )

    completion = client.chat.completions.create(
        model=config.LLM_SMART_MODEL,
        temperature=0.3,
        messages=messages,
    )
    return (completion.choices[0].message.content or "").strip()