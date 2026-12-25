from datetime import date
from decimal import Decimal

from pydantic import computed_field

from app.schemas.evaluation import Recommendation
from app.schemas.records import Record


class ValidationResult(Record):
    order_id: str
    customer_id: str | None
    product_id: str | None
    history_id: str | None
    quantity: int
    destination: str
    last_delivery_date: date
    proposed_unit_price: Decimal | None
    max_unit_price: Decimal | None
    currency: str
    shipping_included: bool | None
    missing_fields: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    recommendation: Recommendation | None = None

    @computed_field
    @property
    def is_complete(self) -> bool:
        return not self.missing_fields


class DeliveryTerms(Record):
    split_permitted: bool
    split_above_units: int | None
    max_delay_days: int
    latest_revised_date: date
    daily_penalty_mad: Decimal
    change_approval: str | None
    source_document: str
    source_clause: str


class CommercialResult(ValidationResult):
    commercial_feasibility: bool | None = None
    within_budget: bool | None = None
    effective_priority: str | None = None
    negotiated_price: Decimal | None = None
    standard_price: Decimal | None = None
    factory_unit_price: Decimal | None = None
    freight_allowance_per_unit: Decimal | None = None
    minimum_authorized_factory_price: Decimal | None = None
    delivery_terms: DeliveryTerms | None = None
    required_approvals: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()

    @property
    def can_plan_conditionally(self) -> bool:
        """Approval can remain open while checking costs and feasibility."""
        return bool(self.required_approvals and self.delivery_terms) and set(self.constraints) <= {
            "DISCOUNT_EXCEEDS_AUTHORITY",
            "PROPOSED_PRICE_EXCEEDS_BUDGET",
            "PROSPECT_REVIEW_REQUIRED",
        }
