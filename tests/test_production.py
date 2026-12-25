from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from math import ceil

import pytest
from sqlalchemy import text

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.production import ProductionResult
from app.services.production import evaluate_production_feasibility


@pytest.fixture
def factory():
    with read_snapshot() as connection:
        yield FactoryRepository(connection)


def test_stock_bypasses_calendar(factory, monkeypatch):
    def unexpected(*args):
        pytest.fail("No schedule needed for finished goods")

    monkeypatch.setattr(factory, "get_production_routing", unexpected)
    result = evaluate_production_feasibility(factory, "CMD007")
    assert result.production_feasibility and result.production_starts == 0
    assert result.earliest_pickup == date(2027, 3, 8)
    assert result.selected is None


def test_late_finish_cannot_ship_same_day(factory):
    result = evaluate_production_feasibility(factory, "CMD001")
    assert result.selected is None and result.recommendation == "REVIEW"
    diagnostic = result.earliest_late_schedule
    assert diagnostic.completion == datetime(2027, 3, 14, 15, 47, tzinfo=UTC)
    assert diagnostic.earliest_pickup > result.last_delivery_date
    assert diagnostic.overtime_minutes == 120
    assert diagnostic.operations[0].overtime_minutes == 0


def test_waiting_saves_money_without_moving_completion(factory):
    result = evaluate_production_feasibility(factory, "CMD002")
    wait = result.selected
    (buy,) = result.alternatives
    assert not wait.supply.purchases and buy.supply.purchases
    assert wait.completion == buy.completion == datetime(2027, 3, 14, 12, 22, tzinfo=UTC)
    assert result.earliest_pickup == date(2027, 3, 15)
    assert buy.new_production_cost_mad - wait.new_production_cost_mad == Decimal("7102.99")
    assert result == evaluate_production_feasibility(factory, "CMD002")


def test_missing_calendar_and_unavailable_supply(factory, monkeypatch):
    monkeypatch.setattr(factory, "get_machine_schedule", lambda _: [])
    missing = evaluate_production_feasibility(factory, "CMD001")
    assert missing.recommendation == "REVIEW" and missing.production_feasibility is None
    supply = evaluate_production_feasibility(factory, "CMD008")
    assert supply.production_feasibility is False
    assert supply.constraints == ("INSUFFICIENT_SUPPLY_BY_REQUIRED_DATE",)


def test_every_schedule_against_snapshot(factory):
    db = factory.connection
    calendar = {}
    for machine in db.scalars(text("SELECT machine_id FROM ordermind.machines")).all():
        calendar[machine] = factory.get_machine_schedule(machine)
    changes = {
        (m, a, b): n
        for m, a, b, n in db.execute(
            text(
                "SELECT machine_id, previous_product, next_product, setup_minutes FROM ordermind.setup_times"
            )
        )
    }
    routes = {
        (p, i, m): r
        for p, i, m, r in db.execute(
            text(
                "SELECT product_id, operation_sequence, machine_id, production_rate FROM ordermind.production_routing"
            )
        )
    }
    counts = Counter()
    for key in db.scalars(
        text("SELECT order_id FROM ordermind.pending_orders ORDER BY order_id")
    ).all():
        result = evaluate_production_feasibility(factory, key)
        if not isinstance(result, ProductionResult):
            counts[result.recommendation.value] += 1
            continue
        if not result.production_starts:
            counts["stock"] += 1
        elif not result.selected:
            counts["review" if result.recommendation == "REVIEW" else "supply"] += 1
        elif result.selected.overtime_minutes:
            assert result.recommendation == "REVIEW" and result.required_approvals
            counts["overtime"] += 1
        else:
            counts["regular"] += 1
        for plan in (result.selected, *result.alternatives, result.earliest_late_schedule):
            if plan is None:
                continue
            assert (plan.earliest_pickup > result.last_delivery_date) == (
                plan is result.earliest_late_schedule
            )
            assert plan.earliest_pickup == plan.completion.date() + timedelta(days=1)
            assert [op.operation_sequence for op in plan.operations] == [1, 2, 3]
            ready = datetime.combine(plan.supply.ready_date, datetime.min.time(), UTC)
            overtime = Counter()
            for op in plan.operations:
                mid = op.machine_id
                assert op.start >= ready
                ready = op.completion
                rate = routes[result.product_id, op.operation_sequence, mid]
                assert sum(s.run_minutes for s in op.segments) == ceil(
                    result.production_starts * 60 / rate
                )
                slots = calendar[mid]
                first = next(i for i, s in enumerate(slots) if s.slot_id == op.segments[0].slot_id)
                prev = next((s for s in reversed(slots[:first]) if s.status == "booked"), None)
                following = next((s for s in slots[first:] if s.status == "booked"), None)
                setup = changes[mid, prev.product_id, result.product_id] if prev else 30
                assert sum(s.setup_minutes for s in op.segments) == setup
                if following:
                    assert (
                        following.setup_minutes + sum(s.restoration_minutes for s in op.segments)
                        >= changes[mid, result.product_id, following.product_id]
                    )
                for part in op.segments:
                    original = next(s for s in slots if s.slot_id == part.slot_id)
                    assert part.machine_id == mid and original.work_date == part.work_date
                    assert original.status in ("available", "overtime")
                    assert (
                        original.start_time <= part.start_time < part.end_time <= original.end_time
                    )
                    minutes = part.run_minutes + part.setup_minutes + part.restoration_minutes
                    assert datetime.combine(part.work_date, part.end_time) - datetime.combine(
                        part.work_date, part.start_time
                    ) == timedelta(minutes=minutes)
                    assert part.overtime_minutes == (
                        minutes if original.status == "overtime" else 0
                    )
                    overtime[mid, part.work_date] += part.overtime_minutes
            assert max(overtime.values()) <= 120
    assert counts == {
        "stock": 19,
        "regular": 46,
        "overtime": 7,
        "review": 13,
        "supply": 1,
        "NEEDS_CLARIFICATION": 14,
    }
