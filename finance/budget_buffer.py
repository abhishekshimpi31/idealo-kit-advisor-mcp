from typing import Any
from pydantic import BaseModel


class BudgetWindow(BaseModel):
    budget_eur: float
    buffer_eur: float
    max_search_price_eur: float
    buffer_pct: float


def calculate_budget_buffer(budget_eur: float) -> BudgetWindow:
    """
    Deterministic dynamic buffer:
    - <= €300:   +20% (min €40)
    - €301-€1000: +15%
    - > €1000:   +12% (capped at €300)
    """
    if budget_eur <= 0:
        raise ValueError("budget_eur must be greater than 0.")

    if budget_eur <= 300:
        buffer = max(40.0, round(budget_eur * 0.20, 2))
    elif budget_eur <= 1000:
        buffer = round(budget_eur * 0.15, 2)
    else:
        buffer = min(300.0, round(budget_eur * 0.12, 2))

    max_price = round(budget_eur + buffer, 2)
    return BudgetWindow(
        budget_eur=round(budget_eur, 2),
        buffer_eur=buffer,
        max_search_price_eur=max_price,
        buffer_pct=round((buffer / budget_eur) * 100, 1),
    )


def evaluate_dip_signal(
    current_price_eur: float,
    min_price_30d_eur: float | None,
    budget_eur: float | None = None,
) -> str:
    """
    Classify 30-day price timing:
    - 'buy_now': current price is within 3% of its 30-day low.
    - 'wait_for_dip': current price is >8% above its 30-day low (or dipped into budget recently).
    - 'neutral': normal fluctuation or missing history.
    """
    if min_price_30d_eur is None or min_price_30d_eur <= 0:
        return "neutral"

    pct_above_low = (current_price_eur - min_price_30d_eur) / min_price_30d_eur
    if pct_above_low <= 0.03:
        return "buy_now"
    if pct_above_low >= 0.08 or (
        budget_eur is not None and current_price_eur > budget_eur and min_price_30d_eur <= budget_eur
    ):
        return "wait_for_dip"
    return "neutral"


def rank_candidates_by_budget_and_relevance(
    candidates: list[dict[str, Any]],
    budget_eur: float | None,
    top_n: int = 8,
) -> list[dict[str, Any]]:
    """
    Deterministic 2-Tier Ranker:
    - Tier 1 (In-Budget): price_eur <= budget_eur, sorted by Qdrant score DESC.
    - Tier 2 (Stretch):   price_eur > budget_eur, sorted by closest to budget ASC, then score DESC.
    If budget_eur is None, sorts purely by Qdrant score DESC.
    """
    if budget_eur is None:
        ranked = sorted(candidates, key=lambda x: float(x.get("score", 0.0)), reverse=True)
        for item in ranked:
            item["budget_status"] = "in_budget"
            item["dip_signal"] = evaluate_dip_signal(
                float(item.get("price_eur", 0.0)),
                item.get("min_price_30d_eur"),
            )
        return ranked[:top_n]

    in_budget: list[dict[str, Any]] = []
    stretch: list[dict[str, Any]] = []

    for raw in candidates:
        item = dict(raw)
        price = float(item.get("price_eur", 0.0))
        item["dip_signal"] = evaluate_dip_signal(price, item.get("min_price_30d_eur"), budget_eur)

        if price <= budget_eur:
            item["budget_status"] = "in_budget"
            in_budget.append(item)
        else:
            item["budget_status"] = "stretch"
            stretch.append(item)

    in_budget.sort(key=lambda x: float(x.get("score", 0.0)), reverse=True)
    stretch.sort(
        key=lambda x: (
            float(x.get("price_eur", 0.0)) - budget_eur,
            -float(x.get("score", 0.0)),
        )
    )

    return (in_budget + stretch)[:top_n]