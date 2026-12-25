from collections import Counter
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.inventory import InventoryPlan
from app.services.inventory import (
    InventoryDataError,
    assess_inventory,
    calculate_production_starts,
)


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


@pytest.mark.parametrize(
    ("shortfall", "expected"), [(0, 0), (1, 2), (98, 100), (99, 102), (41000, 41837)]
)
def test_round_up_only_once(shortfall, expected):
    assert calculate_production_starts(shortfall, Decimal("0.02")) == expected


def test_invalid_yield():
    with pytest.raises(InventoryDataError):
        calculate_production_starts(10, Decimal(1))


def test_finished_only(factory, monkeypatch):
    def unexpected(*args):
        pytest.fail("Stock-only order should skip production lookups")

    monkeypatch.setattr(factory, "get_bill_of_materials", unexpected)
    monkeypatch.setattr(factory, "get_firm_receipts", unexpected)
    plan = assess_inventory(factory, "CMD007")
    assert plan.available_finished_stock == 22000
    assert plan.finished_stock_used == 3000
    assert plan.remaining_finished_stock == 19000
    assert plan.finished_goods_cost_mad == Decimal(8070)
    assert plan.finished_bins[0].item_id == "BOX005-A"
    assert plan.quantity_to_manufacture == plan.production_starts == 0
    assert plan.materials == ()
    assert plan.allocated_material_cost_mad == 0


def test_partial_stock_and_fractional_recipe(factory):
    plan = assess_inventory(factory, "CMD001")
    assert [b.quantity for b in plan.finished_bins] == [5400, 3600]
    assert plan.finished_goods_cost_mad == 41130
    assert plan.quantity_to_manufacture == 41000
    assert plan.production_starts == 41837
    assert {m.material_id: m.quantity for m in plan.materials} == {
        "P01": 41837,
        "G01": Decimal("209.185"),
        "I01": Decimal("83.674"),
        "S01": Decimal("3346.96"),
    }
    assert plan.materials_ready_date == date(2027, 3, 7)


def test_dated_receipts_and_cost(factory):
    plan = assess_inventory(factory, "CMD002")
    board = next(m for m in plan.materials if m.material_id == "P07")
    assert board.quantity == 14031
    assert board.opening_shortage == 12231
    assert [board.shortage_on(date(2027, 3, d)) for d in (9, 10, 11, 12)] == [12231, 7231, 4731, 0]
    assert [(r.purchase_order_id, r.quantity_used) for r in board.receipts] == [
        ("PO025", 5000),
        ("PO026", 2500),
        ("PO027", 4731),
    ]
    assert board.allocated_cost_mad == (
        1800 * Decimal("9.40")
        + 5000 * Decimal("8.95")
        + 2500 * Decimal("9.80")
        + 4731 * Decimal("8.87")
    )
    assert plan.materials_ready_date == date(2027, 3, 12)
    assert not plan.shortages_after_firm_receipts


def test_order_isolation_and_uncovered_quantity(factory):
    before = assess_inventory(factory, "CMD002")
    plan = assess_inventory(factory, "CMD008")
    assert plan.materials_ready_date is None
    assert plan.shortages_after_firm_receipts == {"P07": 24221}
    assert assess_inventory(factory, "CMD002") == before
    assert factory.get_available_inventory("P07").available_quantity == 1800


def test_missing_inputs(factory, monkeypatch):
    assert assess_inventory(factory, "absent") is None
    assert assess_inventory(factory, "CMD015").recommendation == "NEEDS_CLARIFICATION"
    monkeypatch.setattr(factory, "get_bill_of_materials", lambda _: [])
    result = assess_inventory(factory, "CMD001")
    assert result.recommendation == "REVIEW"
    assert "INCOMPLETE_RECIPE:BOX001" in result.constraints


def test_all_independent_plans(factory):
    counts = Counter()
    for key in factory.connection.scalars(
        text("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
    ).all():
        plan = assess_inventory(factory, key)
        if not isinstance(plan, InventoryPlan):
            counts[plan.recommendation.value] += 1
            continue
        assert plan.finished_stock_used + plan.quantity_to_manufacture == plan.quantity
        assert sum(b.quantity for b in plan.finished_bins) == plan.finished_stock_used
        for m in plan.materials:
            assert (
                sum(b.quantity for b in m.bins)
                + sum(r.quantity_used for r in m.receipts)
                + m.remaining_shortage
                == m.quantity
            )
            assert all(0 <= r.quantity_used <= r.unallocated for r in m.receipts)
        if not plan.production_starts:
            counts["stock"] += 1
        elif plan.shortages_after_firm_receipts:
            counts["short"] += 1
        elif plan.materials_ready_date > plan.snapshot_date:
            counts["receipts"] += 1
        else:
            counts["ready"] += 1
    assert counts == {
        "stock": 19,
        "ready": 47,
        "receipts": 11,
        "short": 9,
        "NEEDS_CLARIFICATION": 14,
    }
