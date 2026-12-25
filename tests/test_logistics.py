from collections import Counter
from datetime import date, time, timedelta
from decimal import Decimal
from math import ceil

import httpx
import pytest
from sqlalchemy import text

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.logistics import LogisticsResult
from app.services.commercial import assess_order
from app.services.logistics import evaluate_logistics_feasibility


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_transport_failure_is_review(factory, monkeypatch):
    def interrupted(*args, **kwargs):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx.Client, "get", interrupted)
    result = evaluate_logistics_feasibility(factory, "CMD007")
    assert result.logistics_feasibility is None and result.recommendation == "REVIEW"
    assert "TRANSPORT_SERVICE_UNAVAILABLE" in result.constraints
    assert evaluate_logistics_feasibility(factory, "CMD015").recommendation == "NEEDS_CLARIFICATION"
    assert evaluate_logistics_feasibility(factory, "UNKNOWN") is None


def test_all_delivery_plans(factory):
    ids = factory.connection.scalars(
        text("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
    ).all()
    results = {key: evaluate_logistics_feasibility(factory, key) for key in ids}
    counts = Counter()
    for key, result in results.items():
        if not isinstance(result, LogisticsResult):
            assert result.recommendation == "NEEDS_CLARIFICATION"
            counts["incomplete"] += 1
            continue
        if not result.selected:
            counts["blocked"] += 1
            continue
        counts["change" if result.selected.customer_change_required else "original"] += 1
        order = assess_order(factory, key)
        site = factory.get_receiving_site(order.customer_id)
        product = factory.get_product(order.product_id)
        stock = factory.get_available_inventory(order.product_id).available_quantity
        if result.selected.overtime_minutes:
            assert result.recommendation == "REVIEW"
        for plan in (result.selected, *result.alternatives):
            assert plan.expected_delivery <= order.delivery_terms.latest_revised_date
            assert sum(s.quantity for s in plan.shipments) == order.quantity
            assert sum(s.stock_quantity for s in plan.shipments) == min(stock, order.quantity)
            if len(plan.shipments) > 1:
                assert order.delivery_terms.split_permitted
            if plan.customer_change_required:
                assert order.delivery_terms.change_approval in plan.required_approvals
            pools = Counter()
            windows = []
            for s in plan.shipments:
                q = s.quote
                assert q.pickup_date >= date(2027, 3, 8)
                if s.stock_quantity < s.quantity:
                    assert q.pickup_date >= plan.ready_for_full_pickup
                assert q.destination == site.city and q.origin == "Casablanca"
                assert (
                    ceil(s.quantity / product.boxes_per_pallet)
                    == q.quoted_pallets
                    <= site.max_pallets_per_drop
                )
                pools[q.capacity_id] += q.quoted_pallets
                assert pools[q.capacity_id] <= q.available_capacity
                assert (
                    q.transportation_cost == q.dispatch_cost + q.quoted_pallets * q.price_per_pallet
                )
                assert str(q.expected_arrival.isoweekday()) in site.weekday_mask
                assert (
                    q.arrival_time >= site.opens_at
                    and s.unloading_complete.time() <= site.closes_at
                )
                start = s.unloading_complete - timedelta(minutes=site.unloading_minutes)
                assert start.time() == q.arrival_time and start.date() == q.expected_arrival
                assert all(start >= b or s.unloading_complete <= a for a, b in windows)
                windows.append((start, s.unloading_complete))
                if site.appointment_required:
                    assert start - factory.as_of >= timedelta(hours=site.notice_hours)
    assert counts == {"incomplete": 14, "original": 52, "change": 25, "blocked": 9}
    stock = results["CMD007"]
    assert not stock.shipping_included
    assert stock.selected.pallets_required == 3
    assert stock.selected.expected_delivery == date(2027, 3, 9)
    assert stock.selected.transportation_cost_mad == Decimal("381.83")
    assert stock.selected.shipments[0].unloading_complete.time() == time(11, 30)
    assert stock == evaluate_logistics_feasibility(factory, "CMD007")
    assert results["CMD002"].selected.expected_delivery == date(2027, 3, 15)
    assert results["CMD002"].selected.pallets_required == 64
    assert results["CMD001"].selected.delay_days == 2
    assert results["CMD001"].selected.pallets_required == 100
    assert results["CMD001"].logistics_feasibility is False
    assert results["CMD005"].selected is None
    assert results["CMD008"].logistics_feasibility is None
    assert len(results["CMD020"].selected.shipments) == 4
    assert results["CMD095"].selected.overtime_minutes
