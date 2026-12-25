"""Shared data contracts for later stages. No scheduling or decision rules here."""

from datetime import date, time
from decimal import Decimal
from enum import StrEnum

from pydantic import AwareDatetime

from app.schemas.records import MachineInterval, Record


class Quote(Record):
    quote_id: str
    capacity_id: str
    issued_at: AwareDatetime
    valid_until: AwareDatetime
    quote_validity_hours: int
    currency: str


class SupplierQuote(Quote):
    supplier_id: str
    supplier_name: str
    material_id: str
    unit: str
    available_quantity: int
    minimum_order_quantity: int
    unit_price: Decimal
    lead_time_days: int
    delivery_cost: Decimal
    expected_arrival_date: date
    requested_quantity: int
    total_cost: Decimal


class TransportQuote(Quote):
    carrier_id: str
    carrier_name: str
    origin: str
    destination: str
    available_capacity: int
    pickup_date: date
    pickup_time: time
    expected_arrival: date
    arrival_time: time
    dispatch_cost: Decimal
    price_per_pallet: Decimal
    quoted_pallets: int
    transportation_cost: Decimal
    availability: bool
    tail_lift: bool
    covered_vehicle: bool
    articulated: bool
    rear_unloading: bool


class InventoryAllocation(Record):
    item_id: str
    quantity: Decimal
    unit_cost: Decimal


class MaterialRequirement(Record):
    material_id: str
    quantity: Decimal
    unit: str


class ProductionSegment(MachineInterval):
    operation_sequence: int
    setup_minutes: int
    run_minutes: int
    overtime_minutes: int


class CostBreakdown(Record):
    finished_goods_mad: Decimal
    raw_materials_mad: Decimal
    procurement_freight_mad: Decimal
    machine_cost_mad: Decimal
    labor_mad: Decimal
    overtime_labor_mad: Decimal
    delivery_cost_charged_to_margin_mad: Decimal
    penalties_mad: Decimal


class Recommendation(StrEnum):
    ACCEPT = "ACCEPT"
    RENEGOTIATE = "RENEGOTIATE"
    REJECT = "REJECT"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    REVIEW = "REVIEW"


class Shipment(Record):
    quantity: int
    quote: TransportQuote
