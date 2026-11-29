from typing import Any, Literal
from uuid import uuid4
from pydantic import BaseModel, Field


class ProductCandidate(BaseModel):
    product_ref: str
    name_clean: str
    brand: str = ""
    category: str = ""
    product_type: str = ""
    price_eur: float
    score: float = 0.0
    budget_status: Literal["in_budget", "stretch"] = "in_budget"
    dip_signal: Literal["buy_now", "wait_for_dip", "neutral"] = "neutral"
    min_price_30d_eur: float | None = None
    short_description: str = ""


class KitItem(BaseModel):
    product_ref: str
    name_clean: str
    product_type: str
    price_eur: float
    priority: Literal["core", "essential", "optional"] = "essential"
    min_price_30d_eur: float | None = None


class TurnRecord(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class SessionState(BaseModel):
    session_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    mode: Literal["shopping", "kit_planning", "post_purchase_setup"] = "shopping"

    # User constraints
    category: str | None = None
    budget_eur: float | None = None
    monthly_savings_eur: float | None = None
    use_case: str | None = None
    experience_level: Literal["beginner", "intermediate", "advanced"] | None = None
    preferred_brands: list[str] = Field(default_factory=list)
    owned_gear: list[str] = Field(default_factory=list)

    # Working memory
    shortlist: list[ProductCandidate] = Field(default_factory=list)
    active_kit: list[KitItem] = Field(default_factory=list)
    history: list[TurnRecord] = Field(default_factory=list)

    def add_turn(self, role: Literal["user", "assistant"], content: str, max_turns: int = 8) -> None:
        self.history.append(TurnRecord(role=role, content=content.strip()))
        if len(self.history) > max_turns:
            self.history = self.history[-max_turns:]

    def update_constraints(
    self,
    category: str | None = None,
    budget_eur: float | None = None,
    clear_budget: bool = False,
    monthly_savings_eur: float | None = None,
    use_case: str | None = None,
    preferred_brands: list[str] | None = None,
    owned_gear: list[str] | None = None,
) -> None:
        # Reset category-specific state when switching domains (e.g. home_espresso -> pc_building)
        if category and self.category and category != self.category:
            self.budget_eur = None
            self.monthly_savings_eur = None
            self.use_case = None
            self.preferred_brands = []
            self.shortlist = []
            self.active_kit = []
            self.mode = "discovery"

        if category is not None:
            self.category = category
        if clear_budget:
            self.budget_eur = None
        elif budget_eur is not None:
            self.budget_eur = budget_eur
        if monthly_savings_eur is not None:
            self.monthly_savings_eur = monthly_savings_eur
        if use_case is not None:
            self.use_case = use_case
        if preferred_brands is not None:
            self.preferred_brands = preferred_brands
        if owned_gear is not None:
            self.owned_gear = owned_gear

    def kit_total_eur(self) -> float:
        return round(sum(item.price_eur for item in self.active_kit), 2)

    def to_prompt_context(self) -> str:
        """Compact state summary for Router and Advisor prompts."""
        lines = [
            f"mode={self.mode}",
            f"category={self.category or 'unset'}",
            f"budget_eur={self.budget_eur if self.budget_eur is not None else 'unset'}",
            f"monthly_savings_eur={self.monthly_savings_eur if self.monthly_savings_eur is not None else 'unset'}",
            f"use_case={self.use_case or 'unset'}",
        ]
        if self.preferred_brands:
            lines.append(f"preferred_brands={', '.join(self.preferred_brands)}")
        if self.owned_gear:
            lines.append(f"owned_gear={', '.join(self.owned_gear)}")
        if self.active_kit:
            kit_str = "; ".join(f"{i.name_clean} (€{i.price_eur:,.2f})" for i in self.active_kit)
            lines.append(f"active_kit_total=€{self.kit_total_eur():,.2f} | items=[{kit_str}]")
        if self.shortlist:
            sl_str = "; ".join(
                f"{p.name_clean} (€{p.price_eur:,.2f}, {p.budget_status})"
                for p in self.shortlist[:5]
            )
            lines.append(f"current_shortlist=[{sl_str}]")
        return "\n".join(lines)