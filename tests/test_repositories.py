"""Read the actual opening factory state without consuming any capacity."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.config import SNAPSHOT
from app.database import read_snapshot
from app.repositories import FactoryRepository


@pytest.fixture
def repo():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_all_order_contexts(repo):
    ids = repo.connection.scalars(
        text("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
    ).all()
    assert len(ids) == 100
    orders = [repo.get_order_context(key) for key in ids]
    assert [o.order_id for o in orders] == ids
    assert sum(o.clarification_required for o in orders) == 14
    assert sum(o.product_id is None for o in orders) == 6
    assert sum(o.max_unit_price is None for o in orders) == 4
    assert sum(o.shipping_included is None for o in orders) == 4


def test_commercial_records(repo):
    order = repo.get_order("CMD007")
    context = repo.get_order_context(order.order_id)
    assert context.received_at == SNAPSHOT
    assert context.customer_name == repo.get_customer("C007").name
    assert context.product_id == "BOX005"
    assert context.quantity == 3000
    assert context.pallets == 3
    assert context.boxes_per_pallet == repo.get_product("BOX005").boxes_per_pallet == 1100
    assert context.shipping_included is False
    assert order.proposed_unit_price == Decimal("3.99")
    assert order.max_unit_price == Decimal("4.35")
    assert repo.get_customer_pricing("C007", "BOX005").standard_price == Decimal("4.09")
    site = repo.get_receiving_site("C007")
    assert site.city == context.destination == "Fez"
    assert site.unloading_minutes == 90
    assert repo.get_order_context("CMD007") == context


def test_history_contract_and_deadline(repo):
    context = repo.get_order_context("CMD001")
    latest = repo.get_order_history("C001")[0]
    assert latest.history_id == context.history_id == "H00100"
    assert latest.product_id == context.product_id == "BOX001"
    assert context.last_delivery_date == date(2027, 3, 14)
    assert context.available_finished_stock == 9000
    terms = repo.get_contract_constraints("C001")
    assert terms.source_document == context.source_document == "CTR-C001"
    assert terms.contractual_priority == context.effective_priority == "P1"
    assert terms.split_above_units == 30000
    assert repo.get_contract_constraints("C040") is None
    assert (
        repo.get_order_context("CMD003").effective_priority
        == repo.get_customer("C040").priority_level
    )


def test_missing_values(repo):
    unresolved = repo.get_order_context("CMD015")
    assert (
        unresolved.product_id is unresolved.available_finished_stock is unresolved.pallets is None
    )
    assert repo.get_order_context("CMD018").shipping_included is None
    assert repo.get_order_context("CMD021").max_unit_price is None
    assert repo.get_order("unknown") is None
    assert repo.get_order_context("unknown") is None
    assert repo.get_inventory_bins("unknown") == []


def test_inventory_and_receipts(repo):
    bins = repo.get_inventory_bins("BOX005")
    assert [b.available_quantity for b in bins] == [13200, 8800]
    assert all(b.unit_cost == Decimal("2.69") for b in bins)
    assert (
        sum(b.available_quantity for b in bins)
        == repo.get_order_context("CMD007").available_finished_stock
        == 22000
    )
    assert repo.get_available_inventory("P07").available_quantity == 1800
    receipts = repo.get_firm_receipts("P07")
    assert [(r.purchase_order_id, r.unallocated) for r in receipts] == [
        ("PO025", 5000),
        ("PO026", 2500),
        ("PO027", 5000),
    ]
    assert receipts[-1].expected_arrival_date == date(2027, 3, 12)


def test_routing_and_calendar(repo):
    bom = {row.material_id: row.quantity_per_unit for row in repo.get_bill_of_materials("BOX007")}
    assert bom["G02"] == Decimal("0.0063")
    routes = repo.get_production_routing("BOX001")
    assert {r.operation_sequence for r in routes} == {1, 2, 3}
    assert routes[0].machine_id == "M01"
    assert routes[0].production_rate == 5000
    assert routes[0].hourly_cost == 320
    free = repo.get_machine_availability("M01")
    assert free[0].minutes == 59
    assert free[1].approval_required
    booked = repo.get_machine_schedule("M01")[0]
    assert (booked.assigned_order, booked.product_id) == ("CONF081", "BOX006")
    assert repo.get_setup_times("M01")
    rates = {r.operation: r for r in repo.get_production_costs()}
    assert rates["Printing"].overtime_labor_per_hour == Decimal("172.50")


def test_effective_rules(repo):
    rules = {rule.rule_id: rule for rule in repo.get_business_rules()}
    assert rules["minimum_contribution_margin"].value == Decimal("0.15")
    assert rules["production_loss_rate"].value == Decimal("0.02")
    before = FactoryRepository(repo.connection, datetime(2026, 12, 31, tzinfo=UTC))
    assert before.get_business_rules() == []
