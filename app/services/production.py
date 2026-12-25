"""Join commercial, inventory and supplier evidence to the fixed production calendar."""

from datetime import timedelta

from app.repositories import FactoryRepository
from app.schemas.commercial import CommercialResult
from app.schemas.evaluation import Recommendation
from app.schemas.production import ProductionResult
from app.services.commercial import assess_order
from app.services.inventory import InventoryDataError, plan_inventory
from app.services.procurement import supply_for_plan
from app.services.scheduling import Machine, SchedulingError, schedule_production

OPERATIONS = {1: "Printing", 2: "Cutting", 3: "Folding and gluing"}


def load_machines(factory: FactoryRepository, product: str) -> list[Machine]:
    rates = {r.operation: r for r in factory.get_production_costs()}
    routes = factory.get_production_routing(product)
    if {r.operation_sequence for r in routes} != set(OPERATIONS):
        raise SchedulingError("INCOMPLETE_ROUTING")
    if len({r.machine_id for r in routes}) != len(routes):
        raise SchedulingError("SHARED_MACHINE_BETWEEN_STAGES")
    machines = []
    for route in routes:
        if route.status != "operational":
            continue
        rate = rates.get(route.operation)
        if (
            route.operation != OPERATIONS[route.operation_sequence]
            or not rate
            or rate.currency != "MAD"
            or min(rate.regular_labor_per_hour, rate.overtime_labor_per_hour, route.hourly_cost) < 0
        ):
            raise SchedulingError("INVALID_OPERATION_OR_COST")
        changes = {
            (s.previous_product, s.next_product): s.setup_minutes
            for s in factory.get_setup_times(route.machine_id, product)
        }
        machines.append(
            Machine(route, factory.get_machine_schedule(route.machine_id), changes, rate)
        )
    return machines


def evaluate_production_feasibility(
    factory: FactoryRepository, order_id: str
) -> ProductionResult | CommercialResult | None:
    order = assess_order(factory, order_id)
    if order is None or order.recommendation:
        return order
    return plan_production(factory, order)


def plan_production(
    factory: FactoryRepository, order: CommercialResult
) -> ProductionResult | CommercialResult:
    order_id = order.order_id
    try:
        plan = plan_inventory(factory, order)
    except InventoryDataError as exc:
        return order.model_copy(
            update={
                "recommendation": Recommendation.REVIEW,
                "constraints": (*order.constraints, str(exc)),
            }
        )
    common = {
        "order_id": order_id,
        "product_id": plan.product_id,
        "production_starts": plan.production_starts,
        "quantity_to_manufacture": plan.quantity_to_manufacture,
        "finished_bins": plan.finished_bins,
        "available_finished_stock": plan.available_finished_stock,
        "floor_evidence_ids": tuple(b.item_id for b in plan.finished_bins),
        "last_delivery_date": order.last_delivery_date,
    }
    if not plan.production_starts:
        return ProductionResult(
            **common,
            production_feasibility=True,
            cost_floor_mad=plan.finished_goods_cost_mad,
            earliest_pickup=plan.snapshot_date + timedelta(days=1),
        )

    cutoff = order.last_delivery_date - timedelta(days=1)
    if cutoff < plan.snapshot_date:
        return ProductionResult(
            **common, production_feasibility=False, constraints=("NO_PRODUCTION_DAY",)
        )
    procurement = supply_for_plan(factory, plan, cutoff)
    if procurement.material_cost_floor_mad is not None:
        common["cost_floor_mad"] = (
            plan.finished_goods_cost_mad + procurement.material_cost_floor_mad
        )
        common["floor_evidence_ids"] += procurement.floor_evidence_ids
    if not procurement.options:
        return ProductionResult(
            **common,
            production_feasibility=procurement.procurement_feasibility,
            constraints=procurement.constraints,
            recommendation=procurement.recommendation,
        )
    try:
        rule = next(
            (r for r in factory.get_business_rules() if r.rule_id == "maximum_overtime"), None
        )
        if (
            rule is None
            or rule.unit != "hours_per_machine_day"
            or not 0 <= rule.value <= 2
            or (rule.value * 60) % 1
        ):
            raise SchedulingError("INVALID_OVERTIME_RULE")
        machines = load_machines(factory, plan.product_id)
        candidates = []
        late = []
        for limit in dict.fromkeys((0, int(rule.value * 60))):
            for supply in procurement.options:
                schedule = schedule_production(machines, supply, plan.production_starts, limit)
                if schedule is None:
                    continue
                if schedule.earliest_pickup > order.last_delivery_date:
                    late.append(schedule)
                elif schedule not in candidates:
                    candidates.append(schedule)
    except SchedulingError as exc:
        return ProductionResult(
            **common,
            production_feasibility=None,
            recommendation=Recommendation.REVIEW,
            constraints=(*procurement.constraints, str(exc)),
        )
    if not candidates:
        return ProductionResult(
            **common,
            production_feasibility=None,
            earliest_late_schedule=min(
                late,
                key=lambda s: (s.completion, s.overtime_minutes, s.new_production_cost_mad),
                default=None,
            ),
            recommendation=Recommendation.REVIEW,
            constraints=(*procurement.constraints, "NO_VERIFIED_SCHEDULE_BY_PICKUP_CUTOFF"),
        )
    candidates.sort(
        key=lambda s: (
            bool(s.overtime_minutes),
            s.completion,
            s.new_production_cost_mad,
            s.overtime_minutes,
            s.supply.ready_date,
        )
    )
    best = candidates[0]
    return ProductionResult(
        **common,
        production_feasibility=True,
        earliest_pickup=best.earliest_pickup,
        selected=best,
        alternatives=tuple(candidates[1:]),
        required_approvals=best.required_approvals,
        recommendation=Recommendation.REVIEW
        if best.overtime_minutes
        else procurement.recommendation,
        constraints=procurement.constraints,
    )
