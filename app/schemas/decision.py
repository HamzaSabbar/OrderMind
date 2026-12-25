"""A decision separates the opening proposal from independently checked offers."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import field_serializer

from app.schemas.evaluation import Recommendation
from app.schemas.financial import FinancialCosts, display
from app.schemas.logistics import DeliveryPlan
from app.schemas.production import ProductionSchedule
from app.schemas.records import Record


class Scenario(Record):
    unit_price: Decimal
    last_delivery_date: date
    changes: tuple[str, ...]
    delivery: DeliveryPlan
    schedule: ProductionSchedule | None
    revenue_mad: Decimal
    variable_cost_mad: Decimal
    contribution_margin_mad: Decimal
    margin_ratio: Decimal
    cost_breakdown: FinancialCosts
    required_approvals: tuple[str, ...]
    evidence_ids: tuple[str, ...]

    @field_serializer(
        "revenue_mad",
        "variable_cost_mad",
        "contribution_margin_mad",
        "margin_ratio",
        when_used="json",
    )
    def display_amount(self, value: Decimal):
        return display(value)


class EvaluationResult(Record):
    order_id: str
    product_id: str | None
    quantity: int
    proposed_unit_price: Decimal | None
    max_unit_price: Decimal | None
    shipping_included: bool | None
    last_delivery_date: date
    recommendation: Recommendation
    justification: str
    commercial_feasibility: bool | None = None
    production_feasibility: bool | None = None
    logistics_feasibility: bool | None = None
    financial_feasibility: bool | None = None
    missing_fields: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    required_approvals: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    alternatives: tuple[Scenario, ...] = ()
    available_finished_stock: int | None = None
    finished_stock_used: int | None = None
    quantity_to_manufacture: int | None = None
    production_starts: int | None = None
    schedule: ProductionSchedule | None = None
    delivery: DeliveryPlan | None = None
    pallets_required: int | None = None
    expected_delivery: date | None = None
    cost_breakdown: FinancialCosts | None = None
    revenue_mad: Decimal | None = None
    variable_cost_mad: Decimal | None = None
    contribution_margin_mad: Decimal | None = None
    margin_ratio: Decimal | None = None
    minimum_margin_percent: Decimal | None = None
    checked_through: date | None = None
    cost_floor_mad: Decimal | None = None
    maximum_viable_cost_mad: Decimal | None = None

    @field_serializer(
        "revenue_mad",
        "variable_cost_mad",
        "contribution_margin_mad",
        "margin_ratio",
        "minimum_margin_percent",
        "cost_floor_mad",
        "maximum_viable_cost_mad",
        when_used="json",
    )
    def display_amount(self, value: Decimal | None):
        return display(value)


class Quotation(Record):
    """One selling price and its verified freight basis, in MAD excluding tax."""

    pricing_mode: Literal["AUTOMATIC", "MANUAL"]
    factory_price_source: Literal["NEGOTIATED", "SKU_STANDARD"]
    base_factory_unit_price: Decimal
    standard_unit_price: Decimal
    shipping_included: bool
    transportation_cost_mad: Decimal | None
    freight_allowance_per_unit: Decimal | None
    suggested_unit_price: Decimal | None
    manual_unit_price: Decimal | None
    selling_unit_price: Decimal | None
    effective_factory_unit_price: Decimal | None
    minimum_authorized_factory_price: Decimal
    within_budget: bool | None
    carrier_quote_ids: tuple[str, ...]


class QuotedScenario(Scenario):
    quotation: Quotation


class QuotedEvaluation(EvaluationResult):
    """Structured intake only. The stored-order API keeps its original model."""

    quotation: Quotation
    alternatives: tuple[QuotedScenario, ...] = ()
