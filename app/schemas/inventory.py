"""Source-level quantities and costs for a single hypothetical factory allocation."""

from datetime import date
from decimal import Decimal

from pydantic import computed_field

from app.schemas.evaluation import InventoryAllocation, MaterialRequirement
from app.schemas.records import Receipt, Record


class BinDraw(InventoryAllocation):
    @computed_field
    @property
    def cost_mad(self) -> Decimal:
        return self.quantity * self.unit_cost


class ReceiptDraw(Receipt):
    quantity_used: Decimal

    @computed_field
    @property
    def cost_mad(self) -> Decimal:
        return self.quantity_used * self.unit_price


class MaterialAvailability(MaterialRequirement):
    available_stock: Decimal
    bins: tuple[BinDraw, ...]
    receipts: tuple[ReceiptDraw, ...]
    ready_date: date | None

    def shortage_on(self, day: date) -> Decimal:
        """Net shortage at the start of a planning day, including that day's receipts."""
        incoming = sum(r.unallocated for r in self.receipts if r.expected_arrival_date <= day)
        return max(Decimal(0), self.quantity - self.available_stock - incoming)

    @computed_field
    @property
    def opening_shortage(self) -> Decimal:
        return max(Decimal(0), self.quantity - self.available_stock)

    @computed_field
    @property
    def remaining_shortage(self) -> Decimal:
        return self.opening_shortage - sum(r.quantity_used for r in self.receipts)

    @computed_field
    @property
    def allocated_cost_mad(self) -> Decimal:
        return sum((b.cost_mad for b in self.bins), Decimal(0)) + sum(
            r.cost_mad for r in self.receipts
        )


class InventoryPlan(Record):
    order_id: str
    product_id: str
    quantity: int
    snapshot_date: date
    available_finished_stock: int
    finished_stock_used: int
    finished_bins: tuple[BinDraw, ...]
    quantity_to_manufacture: int
    production_loss_rate: Decimal | None
    production_starts: int
    materials: tuple[MaterialAvailability, ...]

    @computed_field
    @property
    def remaining_finished_stock(self) -> int:
        return self.available_finished_stock - self.finished_stock_used

    @computed_field
    @property
    def finished_goods_cost_mad(self) -> Decimal:
        return sum((b.cost_mad for b in self.finished_bins), Decimal(0))

    @computed_field
    @property
    def allocated_material_cost_mad(self) -> Decimal:
        return sum((m.allocated_cost_mad for m in self.materials), Decimal(0))

    @computed_field
    @property
    def materials_ready_date(self) -> date | None:
        if not self.materials or any(m.ready_date is None for m in self.materials):
            return None
        return max(m.ready_date for m in self.materials)

    @computed_field
    @property
    def shortages_after_firm_receipts(self) -> dict[str, Decimal]:
        return {m.material_id: m.remaining_shortage for m in self.materials if m.remaining_shortage}
