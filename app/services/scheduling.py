"""Earliest feasible placement on fixed, half-open machine calendars."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from app.schemas.procurement import SupplyOption
from app.schemas.production import Operation, ProductionSchedule, Segment
from app.schemas.records import ProductionCost, Route, ScheduledSlot

MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)


class SchedulingError(ValueError):
    """The calendar or routing cannot support a reliable answer."""


def calculate_processing_time(starts: int, rate: int) -> int:
    if starts <= 0 or rate <= 0:
        raise SchedulingError("INVALID_PROCESSING_INPUT")
    return (starts * 60 + rate - 1) // rate


def calculate_setup_time(
    previous: str | None, product: str, matrix: dict[tuple[str, str], int]
) -> int:
    if previous is None:
        return 30
    minutes = matrix.get((previous, product))
    if minutes is None or minutes < 0:
        raise SchedulingError(f"MISSING_CHANGEOVER:{previous}:{product}")
    return minutes


@dataclass(frozen=True)
class Window:
    slot: ScheduledSlot
    start: datetime
    end: datetime
    previous: str | None
    following: ScheduledSlot | None
    maintenance_count: int


@dataclass(frozen=True)
class Machine:
    route: Route
    slots: list[ScheduledSlot]
    changes: dict[tuple[str, str], int]
    labor: ProductionCost


def _windows(machine: Machine, overtime_limit: int) -> list[Window]:
    following = None
    next_jobs = {}
    slots = sorted(machine.slots, key=lambda s: (s.work_date, s.start_time))
    for s in reversed(slots):
        if s.status == "booked":
            if not s.product_id or s.setup_minutes < 0:
                raise SchedulingError(f"INVALID_BOOKING:{s.slot_id}")
            following = s
        next_jobs[s.slot_id] = following

    previous = None
    maintenance_count = 0
    last_end = None
    result = []
    for s in slots:
        start = datetime.combine(s.work_date, s.start_time, UTC)
        end = datetime.combine(s.work_date, s.end_time, UTC)
        if (
            s.machine_id != machine.route.machine_id
            or end <= start
            or (last_end and start < last_end)
        ):
            raise SchedulingError(f"INVALID_CALENDAR:{s.slot_id}")
        last_end = end
        if s.status == "booked":
            previous = s.product_id
            continue
        if s.status == "maintenance":
            maintenance_count += 1
            continue
        if s.status not in ("available", "overtime"):
            raise SchedulingError(f"UNKNOWN_SLOT:{s.slot_id}")
        regular_end = datetime.combine(s.work_date, time(16), UTC)
        if s.status == "overtime":
            start = max(start, regular_end)
            end = min(end, regular_end + overtime_limit * MINUTE)
        else:
            start = max(start, datetime.combine(s.work_date, time(8), UTC))
            end = min(end, regular_end)
        if start < end:
            result.append(Window(s, start, end, previous, next_jobs[s.slot_id], maintenance_count))
    return result


def _continues(a: Window, b: Window) -> bool:
    # Never cross a booking, a daytime gap, maintenance or a missing day.
    if a.following != b.following or a.maintenance_count != b.maintenance_count:
        return False
    return a.end == b.start or (
        a.end.time() in (time(16), time(18))
        and b.start.time() == time(8)
        and b.start.date() == a.end.date() + DAY
    )


def _place(machine: Machine, windows: list[Window], ready: datetime, run: int) -> Operation | None:
    first = windows[0]
    route = machine.route
    setup = calculate_setup_time(first.previous, route.product_id, machine.changes)
    following = first.following
    restore = 0
    if following:
        needed = calculate_setup_time(route.product_id, following.product_id, machine.changes)
        restore = max(0, needed - following.setup_minutes)
    segments = []
    completion = None
    total = setup + run + restore
    for w in windows:
        start = max(ready, w.start)
        capacity = (w.end - start) // MINUTE
        if capacity <= 0:
            continue
        used_setup = min(capacity, setup)
        setup -= used_setup
        used_run = min(capacity - used_setup, run)
        run -= used_run
        if not run and completion is None:
            completion = start + (used_setup + used_run) * MINUTE
        extra = min(capacity - used_setup - used_run, restore)
        restore -= extra
        minutes = used_setup + used_run + extra
        segments.append(
            Segment(
                slot_id=w.slot.slot_id,
                machine_id=route.machine_id,
                work_date=w.slot.work_date,
                start_time=start.time(),
                end_time=(start + minutes * MINUTE).time(),
                operation_sequence=route.operation_sequence,
                setup_minutes=used_setup,
                run_minutes=used_run,
                restoration_minutes=extra,
                overtime_minutes=minutes if w.slot.status == "overtime" else 0,
            )
        )
        if not (setup or run or restore):
            ot = sum(s.overtime_minutes for s in segments)
            return Operation(
                operation_sequence=route.operation_sequence,
                operation=route.operation,
                machine_id=route.machine_id,
                production_rate=route.production_rate,
                previous_product=first.previous,
                next_booking=following.slot_id if following else None,
                start=max(first.start, ready),
                completion=completion,
                segments=tuple(segments),
                machine_cost_mad=route.hourly_cost * total / 60,
                regular_labor_mad=machine.labor.regular_labor_per_hour * (total - ot) / 60,
                overtime_labor_mad=machine.labor.overtime_labor_per_hour * ot / 60,
            )
    return None


def find_earliest_feasible_slot(
    machine: Machine, ready: datetime, starts: int, overtime_limit: int = 0
) -> Operation | None:
    if not 0 <= overtime_limit <= 120:
        raise SchedulingError("INVALID_OVERTIME_LIMIT")
    if machine.route.status != "operational":
        return None
    run = calculate_processing_time(starts, machine.route.production_rate)
    block = []
    for w in _windows(machine, overtime_limit):
        if w.end <= ready:
            continue
        if block and not _continues(block[-1], w):
            operation = _place(machine, block, ready, run)
            if operation:
                return operation
            block = []
        block.append(w)
    return _place(machine, block, ready, run) if block else None


def schedule_operation(
    machines: list[Machine], ready: datetime, starts: int, overtime_limit: int
) -> Operation | None:
    choices = [find_earliest_feasible_slot(m, ready, starts, overtime_limit) for m in machines]
    return min(
        (op for op in choices if op is not None),
        key=lambda op: (op.completion, op.overtime_minutes, op.cost_mad, op.machine_id),
        default=None,
    )


def schedule_production(
    machines: list[Machine], supply: SupplyOption, starts: int, overtime_limit: int = 0
) -> ProductionSchedule | None:
    ready = datetime.combine(supply.ready_date, time(8), UTC)
    # Try regular and extended shifts independently at each stage. Early
    # printing in overtime can be wasted if the cutter is booked until tomorrow.
    paths: list[tuple[Operation, ...]] = [()]
    for sequence in (1, 2, 3):
        candidates = [m for m in machines if m.route.operation_sequence == sequence]
        extended = []
        for path in paths:
            earliest = path[-1].completion if path else ready
            for limit in dict.fromkeys((0, overtime_limit)):
                op = schedule_operation(candidates, earliest, starts, limit)
                if op and (*path, op) not in extended:
                    extended.append((*path, op))
        if not extended:
            return None
        paths = extended
    return min(
        (ProductionSchedule(supply=supply, operations=path) for path in paths),
        key=lambda s: (s.completion, s.overtime_minutes, s.processing_cost_mad),
    )
