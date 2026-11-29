import math
from pydantic import BaseModel, Field

from agents.session_state import KitItem
from finance.budget_buffer import evaluate_dip_signal

PRIORITY_ORDER = {"core": 0, "essential": 1, "optional": 2}


class PlannedStage(BaseModel):
    stage_number: int
    label: str
    months_from_now: int
    items: list[KitItem] = Field(default_factory=list)
    stage_cost_eur: float = 0.0
    remaining_cash_after_eur: float = 0.0


class StagedKitPlan(BaseModel):
    total_kit_cost_eur: float
    starting_budget_eur: float
    monthly_savings_eur: float
    can_buy_all_now: bool
    shortfall_eur: float
    months_to_complete: int
    stages: list[PlannedStage] = Field(default_factory=list)
    timing_notes: list[str] = Field(default_factory=list)


def build_staged_kit_plan(
    items: list[KitItem],
    starting_budget_eur: float,
    monthly_savings_eur: float = 0.0,
) -> StagedKitPlan:
    """
    Deterministically schedules a multi-item kit across purchase stages:
    - Stage 0 (Buy Now): Fits highest-priority items into `starting_budget_eur`.
    - Subsequent Stages: Accumulates `monthly_savings_eur` until each remaining item is affordable.
    """
    if not items:
        return StagedKitPlan(
            total_kit_cost_eur=0.0,
            starting_budget_eur=starting_budget_eur,
            monthly_savings_eur=monthly_savings_eur,
            can_buy_all_now=True,
            shortfall_eur=0.0,
            months_to_complete=0,
        )

    # Sort by priority (core -> essential -> optional), then cheaper items first within same tier
    ordered = sorted(items, key=lambda i: (PRIORITY_ORDER[i.priority], i.price_eur))
    total_cost = round(sum(i.price_eur for i in ordered), 2)
    shortfall = round(max(0.0, total_cost - starting_budget_eur), 2)

    timing_notes: list[str] = []
    for item in ordered:
        sig = evaluate_dip_signal(item.price_eur, item.min_price_30d_eur)
        if sig == "buy_now":
            timing_notes.append(f"BUY NOW: {item.name_clean} (€{item.price_eur:,.2f} is near its 30-day low).")
        elif sig == "wait_for_dip" and item.min_price_30d_eur:
            timing_notes.append(
                f"WAIT FOR DIP: {item.name_clean} is €{item.price_eur:,.2f} now vs €{item.min_price_30d_eur:,.2f} 30-day low."
            )

    # Stage 1: Buy Now
    buy_now_items: list[KitItem] = []
    deferred: list[KitItem] = []
    cash = float(starting_budget_eur)

    for item in ordered:
        if item.price_eur <= cash:
            buy_now_items.append(item)
            cash = round(cash - item.price_eur, 2)
        else:
            deferred.append(item)

    stages: list[PlannedStage] = []
    if buy_now_items:
        stages.append(
            PlannedStage(
                stage_number=1,
                label="Stage 1: Buy Now",
                months_from_now=0,
                items=buy_now_items,
                stage_cost_eur=round(sum(i.price_eur for i in buy_now_items), 2),
                remaining_cash_after_eur=cash,
            )
        )

    if not deferred:
        return StagedKitPlan(
            total_kit_cost_eur=total_cost,
            starting_budget_eur=starting_budget_eur,
            monthly_savings_eur=monthly_savings_eur,
            can_buy_all_now=True,
            shortfall_eur=0.0,
            months_to_complete=0,
            stages=stages,
            timing_notes=timing_notes,
        )

    # Future stages if monthly_savings_eur > 0
    if monthly_savings_eur <= 0:
        stages.append(
            PlannedStage(
                stage_number=len(stages) + 1,
                label="Deferred (Save Later)",
                months_from_now=0,
                items=deferred,
                stage_cost_eur=round(sum(i.price_eur for i in deferred), 2),
                remaining_cash_after_eur=cash,
            )
        )
        return StagedKitPlan(
            total_kit_cost_eur=total_cost,
            starting_budget_eur=starting_budget_eur,
            monthly_savings_eur=0.0,
            can_buy_all_now=False,
            shortfall_eur=shortfall,
            months_to_complete=0,
            stages=stages,
            timing_notes=timing_notes,
        )

    current_month = 0
    remaining = list(deferred)
    while remaining:
        next_item = remaining[0]
        needed = max(0.0, next_item.price_eur - cash)
        months_to_wait = math.ceil(needed / monthly_savings_eur) if needed > 0 else 0
        current_month += months_to_wait
        cash = round(cash + months_to_wait * monthly_savings_eur, 2)

        stage_items: list[KitItem] = []
        still_left: list[KitItem] = []
        for item in remaining:
            if item.price_eur <= cash:
                stage_items.append(item)
                cash = round(cash - item.price_eur, 2)
            else:
                still_left.append(item)

        stages.append(
            PlannedStage(
                stage_number=len(stages) + 1,
                label=f"Stage {len(stages) + 1}: Month {current_month}",
                months_from_now=current_month,
                items=stage_items,
                stage_cost_eur=round(sum(i.price_eur for i in stage_items), 2),
                remaining_cash_after_eur=cash,
            )
        )
        remaining = still_left

    return StagedKitPlan(
        total_kit_cost_eur=total_cost,
        starting_budget_eur=starting_budget_eur,
        monthly_savings_eur=monthly_savings_eur,
        can_buy_all_now=False,
        shortfall_eur=shortfall,
        months_to_complete=current_month,
        stages=stages,
        timing_notes=timing_notes,
    )