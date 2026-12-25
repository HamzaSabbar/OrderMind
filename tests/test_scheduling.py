"""Hand-sized calendars for exact feasibility and cost boundaries."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest

from app.schemas.records import ProductionCost, Route, ScheduledSlot
from app.services.scheduling import (
    Machine,
    SchedulingError,
    calculate_processing_time,
    calculate_setup_time,
    find_earliest_feasible_slot,
    schedule_operation,
)

START = datetime(2027, 3, 8, 8, tzinfo=UTC)


def slot(day, start, end, status="available", product=None, setup=0, machine="M01"):
    return ScheduledSlot(
        slot_id=f"{machine}-{day}-{start}",
        machine_id=machine,
        work_date=(START + timedelta(days=day)).date(),
        start_time=time.fromisoformat(start),
        end_time=time.fromisoformat(end),
        status=status,
        product_id=product,
        setup_minutes=setup,
        assigned_order="FIXED" if product else None,
        operation_sequence=1 if product else None,
        run_minutes=0,
    )


def press(*slots, machine="M01", rate=60):
    return Machine(
        Route(
            product_id="B",
            operation_sequence=1,
            operation="Printing",
            machine_id=machine,
            production_rate=rate,
            status="operational",
            hourly_cost=120,
        ),
        list(slots),
        {("A", "B"): 10, ("B", "A"): 12, ("B", "C"): 25, ("C", "B"): 0},
        ProductionCost(
            operation="Printing",
            regular_labor_per_hour=60,
            overtime_labor_per_hour=90,
            currency="MAD",
        ),
    )


def test_integer_minutes_and_setups():
    assert calculate_processing_time(41837, 5600) == 449
    assert calculate_processing_time(5000, 5000) == 60
    assert calculate_setup_time(None, "B", {}) == 30
    with pytest.raises(SchedulingError):
        calculate_setup_time("A", "B", {})
    with pytest.raises(SchedulingError):
        calculate_processing_time(1, 0)


def test_both_boundaries_exact_fit_and_one_minute_short():
    machine = press(
        slot(0, "08:00", "09:00", "booked", "A"),
        slot(0, "09:00", "10:00"),
        slot(0, "10:00", "11:00", "booked", "C", 15),
    )
    op = find_earliest_feasible_slot(machine, START, 40)
    (part,) = op.segments
    assert (part.setup_minutes, part.run_minutes, part.restoration_minutes) == (10, 40, 10)
    assert op.completion.time() == time(9, 50)
    assert part.end_time == time(10)
    assert op.cost_mad == 180
    assert find_earliest_feasible_slot(machine, START, 41) is None


def test_overnight_preserves_setup_and_machine():
    machine = press(
        slot(0, "15:00", "16:00"), slot(0, "16:00", "18:00", "overtime"), slot(1, "08:00", "16:00")
    )
    op = find_earliest_feasible_slot(machine, START, 100)
    assert op.completion == START + timedelta(days=1, minutes=70)
    assert [(s.setup_minutes, s.run_minutes) for s in op.segments] == [(30, 30), (0, 70)]
    assert op.overtime_minutes == 0


def test_overtime_limit_and_full_crew_rate():
    machine = press(slot(0, "15:45", "16:00"), slot(0, "16:00", "19:00", "overtime"))
    assert find_earliest_feasible_slot(machine, START, 105) is None
    op = find_earliest_feasible_slot(machine, START, 105, 120)
    assert op.completion.time() == time(18)
    assert op.overtime_minutes == 120
    assert op.machine_cost_mad == 270
    assert op.regular_labor_mad == 15
    assert op.overtime_labor_mad == 180
    assert find_earliest_feasible_slot(machine, START, 106, 120) is None


@pytest.mark.parametrize("blocked", ["maintenance", "booked", "missing"])
def test_no_continuation_over_blocked_or_missing_days(blocked):
    slots = [slot(0, "15:00", "16:00"), slot(2, "08:00", "09:00")]
    if blocked != "missing":
        slots.append(slot(1, "08:00", "16:00", blocked, "A" if blocked == "booked" else None))
    assert find_earliest_feasible_slot(press(*slots), START, 80) is None


def test_known_product_across_idle_and_same_day_maintenance():
    machine = press(
        slot(0, "08:00", "09:00", "booked", "A"),
        slot(0, "09:00", "09:30"),
        slot(0, "09:30", "10:30", "maintenance"),
        slot(0, "10:30", "11:30"),
    )
    op = find_earliest_feasible_slot(machine, START, 40)
    assert op.start.time() == time(10, 30)
    assert op.segments[0].setup_minutes == 10


def test_machine_choice_uses_completion_and_stable_ties():
    a = press(slot(0, "08:00", "16:00"))
    b = press(slot(0, "08:00", "16:00", machine="M02"), machine="M02")
    assert schedule_operation([b, a], START, 120, 0).machine_id == "M01"
    fast = press(slot(0, "08:30", "16:00", machine="M03"), machine="M03", rate=120)
    assert schedule_operation([a, fast], START, 120, 0).machine_id == "M03"
    assert schedule_operation([fast], START, 120, 0).cost_mad == Decimal(270)
