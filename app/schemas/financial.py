"""MAD excluding tax. Only presentation values are rounded to centimes."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import field_serializer

from app.schemas.evaluation import CostBreakdown, Recommendation
from app.schemas.records import Record


def display(value: Decimal | None) -> str | None:
    return (
        str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if value is not None else None
    )


class FinancialCosts(CostBreakdown):
    @property
    def total(self) -> Decimal:
        return sum(self.model_dump().values(), Decimal(0))

    @field_serializer("*", when_used="json")
    def display_cost(self, value: Decimal):
        return display(value)


class MarginAssessment(Record):
    variable_cost_mad: Decimal
    contribution_margin_mad: Decimal
    margin_ratio: Decimal | None
    financial_feasibility: bool
    minimum_unit_price_mad: Decimal
    minimum_within_budget: bool
    minimum_without_discount_approval_mad: Decimal
    fits_budget_without_discount_approval: bool

    @field_serializer(
        "variable_cost_mad", "contribution_margin_mad", "margin_ratio", when_used="json"
    )
    def display_amount(self, value: Decimal | None):
        return display(value)


class FinancialPlan(MarginAssessment):
    production_option: str
    expected_delivery: date
    customer_change_required: bool
    required_approvals: tuple[str, ...]
    transportation_cost_mad: Decimal
    late_days: int
    cost_breakdown: FinancialCosts
    evidence_ids: tuple[str, ...]
    if_deadline_amended_to_arrival: MarginAssessment | None = None


class FinancialResult(Record):
    order_id: str
    quantity: int
    currency: str
    proposed_unit_price: Decimal
    max_unit_price: Decimal
    within_budget: bool
    shipping_included: bool
    binding_deadline: date
    revenue_mad: Decimal
    minimum_margin_percent: Decimal
    financial_feasibility: bool | None
    selected: FinancialPlan | None = None
    alternatives: tuple[FinancialPlan, ...] = ()
    constraints: tuple[str, ...] = ()
    recommendation: Recommendation | None = None

    @field_serializer("revenue_mad", "minimum_margin_percent", when_used="json")
    def display_amount(self, value: Decimal):
        return display(value)
