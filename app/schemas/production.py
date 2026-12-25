"""A hypothetical production schedule. All factory timestamps use fixed UTC."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import computed_field

from app.schemas.evaluation import ProductionSegment, Recommendation
from app.schemas.inventory import BinDraw
from app.schemas.procurement import SupplyOption
from app.schemas.records import Record


class Segment(ProductionSegment):
    slot_id: str
    # Extra changeover time owed to the next confirmed job.
    restoration_minutes: int


class Operation(Record):
    operation_sequence: int
    operation: str
    machine_id: str
    production_rate: int
    previous_product: str | None
    next_booking: str | None
    start: datetime
    completion: datetime
    segments: tuple[Segment, ...]
    machine_cost_mad: Decimal
    regular_labor_mad: Decimal
    overtime_labor_mad: Decimal

    @computed_field
    @property
    def overtime_minutes(self) -> int:
        return sum(s.overtime_minutes for s in self.segments)

    @computed_field
    @property
    def cost_mad(self) -> Decimal:
        return self.machine_cost_mad + self.regular_labor_mad + self.overtime_labor_mad


class ProductionSchedule(Record):
    supply: SupplyOption
    operations: tuple[Operation, ...]

    @computed_field
    @property
    def completion(self) -> datetime:
        return self.operations[-1].completion

    @computed_field
    @property
    def earliest_pickup(self) -> date:
        return self.completion.date() + timedelta(days=1)

    @computed_field
    @property
    def overtime_minutes(self) -> int:
        return sum(op.overtime_minutes for op in self.operations)

    @computed_field
    @property
    def required_approvals(self) -> tuple[str, ...]:
        return ("Plant manager approval for overtime",) if self.overtime_minutes else ()

    @computed_field
    @property
    def processing_cost_mad(self) -> Decimal:
        return sum((op.cost_mad for op in self.operations), Decimal(0))

    @computed_field
    @property
    def new_production_cost_mad(self) -> Decimal:
        return self.supply.landed_cost_mad + self.processing_cost_mad


class ProductionResult(Record):
    order_id: str
    product_id: str
    quantity_to_manufacture: int
    production_starts: int
    last_delivery_date: date
    production_feasibility: bool | None
    finished_bins: tuple[BinDraw, ...]
    available_finished_stock: int
    cost_floor_mad: Decimal | None = None
    floor_evidence_ids: tuple[str, ...] = ()
    earliest_pickup: date | None = None
    selected: ProductionSchedule | None = None
    earliest_late_schedule: ProductionSchedule | None = None
    alternatives: tuple[ProductionSchedule, ...] = ()
    constraints: tuple[str, ...] = ()
    required_approvals: tuple[str, ...] = ()
    recommendation: Recommendation | None = None

    def schedules(self) -> dict[str, ProductionSchedule | None]:
        """Use the same schedule identifiers for carrier selection and costing."""
        if not self.production_starts:
            return {"stock": None}
        options = {}
        if self.selected:
            options["selected"] = self.selected
        for i, schedule in enumerate(self.alternatives, 1):
            options[f"alternative_{i}"] = schedule
        if self.earliest_late_schedule:
            options["earliest_late_schedule"] = self.earliest_late_schedule
        return options
