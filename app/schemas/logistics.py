from datetime import date, datetime
from decimal import Decimal

from pydantic import computed_field

from app.schemas.evaluation import Recommendation, Shipment
from app.schemas.records import Record


class Drop(Shipment):
    unloading_complete: datetime
    stock_quantity: int


class DeliveryPlan(Record):
    production_option: str
    ready_for_full_pickup: date
    shipments: tuple[Drop, ...]
    required_approvals: tuple[str, ...]
    overtime_minutes: int
    delay_days: int
    receiving_requirements: tuple[str, ...]

    @computed_field
    @property
    def expected_delivery(self) -> date:
        return max(s.quote.expected_arrival for s in self.shipments)

    @computed_field
    @property
    def pallets_required(self) -> int:
        return sum(s.quote.quoted_pallets for s in self.shipments)

    @computed_field
    @property
    def transportation_cost_mad(self) -> Decimal:
        return sum((s.quote.transportation_cost for s in self.shipments), Decimal(0))

    @computed_field
    @property
    def customer_change_required(self) -> bool:
        return bool(self.delay_days or len(self.shipments) > 1)


class LogisticsResult(Record):
    order_id: str
    site_id: str
    last_delivery_date: date
    shipping_included: bool
    logistics_feasibility: bool | None
    selected: DeliveryPlan | None = None
    alternatives: tuple[DeliveryPlan, ...] = ()
    constraints: tuple[str, ...] = ()
    recommendation: Recommendation | None = None
