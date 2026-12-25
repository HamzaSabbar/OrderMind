"""PostgreSQL rows. Preserve unknown commercial terms instead of guessing defaults."""

from datetime import date, time
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Order(Record):
    order_id: str
    batch_id: str
    received_at: AwareDatetime
    customer_id: str
    product_id: str | None
    product_description: str
    quantity: int
    delivery_deadline: date
    deadline_inclusive: bool
    destination: str
    max_unit_price: Decimal | None
    proposed_unit_price: Decimal | None
    currency: str
    shipping_included: bool | None
    product_resolution: str
    history_id: str | None
    clarification_required: bool
    missing_fields: str | None
    source_format: str
    source_path: str


class OrderContext(Order):
    customer_name: str
    effective_priority: str
    last_delivery_date: date
    boxes_per_pallet: int | None
    pallets: int | None
    negotiated_price: Decimal | None
    standard_price: Decimal | None
    source_document: str | None
    available_finished_stock: Decimal | None


class Customer(Record):
    customer_id: str
    name: str
    city: str
    priority_level: str
    sector: str
    email: str


class Product(Record):
    product_id: str
    name: str
    length_mm: int
    width_mm: int
    height_mm: int
    cardboard_type: str
    printing_specifications: str
    boxes_per_pallet: int
    standard_unit_price: Decimal


class Pricing(Record):
    customer_id: str
    product_id: str
    negotiated_price: Decimal
    standard_price: Decimal
    currency: str


class Contract(Record):
    customer_id: str
    contractual_priority: str
    split_delivery_allowed: bool
    split_above_units: int | None
    max_delay_days: int
    daily_penalty: Decimal
    currency: str
    approval_requirements: str
    source_document: str
    source_clause: str
    validation_status: str


class History(Record):
    history_id: str
    customer_id: str
    product_id: str
    quantity: int
    price: Decimal
    order_date: date
    currency: str


class DeliverySite(Record):
    site_id: str
    city: str
    weekday_mask: str
    opens_at: time
    closes_at: time
    unloading_minutes: int
    appointment_required: bool
    notice_hours: int
    max_pallets_per_drop: int


class ReceivingSite(DeliverySite):
    customer_id: str
    delivery_restrictions: str

    @property
    def restrictions(self) -> tuple[str, ...]:
        return (self.delivery_restrictions,)


class SuppliedSite(DeliverySite):
    restrictions: tuple[str, ...]


class Inventory(Record):
    item_code: str
    item_type: str
    unit: str
    physical_quantity: Decimal
    reserved_quantity: Decimal
    safety_stock: Decimal
    available_quantity: Decimal


class InventoryBin(Inventory):
    item_id: str
    bin_code: str
    unit_cost: Decimal


class Receipt(Record):
    purchase_order_id: str
    material_id: str
    supplier_id: str
    expected_arrival_date: date
    unallocated: Decimal
    unit: str
    unit_price: Decimal


class Ingredient(Record):
    product_id: str
    material_id: str
    quantity_per_unit: Decimal
    unit: str


class Route(Record):
    product_id: str
    operation_sequence: int
    operation: str
    machine_id: str
    production_rate: int
    status: str
    hourly_cost: Decimal


class MachineInterval(Record):
    machine_id: str
    work_date: date
    start_time: time
    end_time: time


class FreeSlot(MachineInterval):
    minutes: int
    approval_required: bool


class ScheduledSlot(MachineInterval):
    slot_id: str
    status: str
    assigned_order: str | None
    product_id: str | None
    operation_sequence: int | None
    setup_minutes: int
    run_minutes: int


class SetupTime(Record):
    machine_id: str
    previous_product: str
    next_product: str
    setup_minutes: int


class ProductionCost(Record):
    operation: str
    regular_labor_per_hour: Decimal
    overtime_labor_per_hour: Decimal
    currency: str


class BusinessRule(Record):
    rule_id: str
    value: Decimal
    unit: str
    effective_date: date
    source_document: str
