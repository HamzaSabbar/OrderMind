from datetime import date
from decimal import Decimal

from pydantic import computed_field

from app.schemas.evaluation import Recommendation, SupplierQuote
from app.schemas.inventory import ReceiptDraw
from app.schemas.records import Record


class Purchase(Record):
    quote: SupplierQuote
    quantity_used: Decimal

    @computed_field
    @property
    def surplus(self) -> Decimal:
        return self.quote.requested_quantity - self.quantity_used


class SupplyOption(Record):
    ready_date: date
    stock_cost_mad: Decimal
    receipts: tuple[ReceiptDraw, ...]
    purchases: tuple[Purchase, ...]

    @computed_field
    @property
    def purchase_total_mad(self) -> Decimal:
        return sum((p.quote.total_cost for p in self.purchases), Decimal(0))

    @computed_field
    @property
    def inbound_freight_mad(self) -> Decimal:
        return sum((p.quote.delivery_cost for p in self.purchases), Decimal(0))

    @computed_field
    @property
    def material_cost_mad(self) -> Decimal:
        """Cost of consumed inputs only. Freight is reported separately."""
        return (
            self.stock_cost_mad
            + sum(r.cost_mad for r in self.receipts)
            + sum(p.quantity_used * p.quote.unit_price for p in self.purchases)
        )

    @computed_field
    @property
    def landed_cost_mad(self) -> Decimal:
        return self.material_cost_mad + self.inbound_freight_mad


class ProcurementResult(Record):
    order_id: str
    required_date: date
    production_starts: int
    shortages_by_required_date: dict[str, Decimal]
    material_cost_floor_mad: Decimal | None = None
    floor_evidence_ids: tuple[str, ...] = ()
    procurement_feasibility: bool | None
    options: tuple[SupplyOption, ...] = ()
    constraints: tuple[str, ...] = ()
    recommendation: Recommendation | None = None
